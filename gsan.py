#!/usr/bin/env python3
"""gsan.py - menú de botones para el fork GtasaRewind (Termux).

Uso:  python gsan.py            -> menú (botones si hay Termux:API, si no numerado)
      python gsan.py rename     -> workflow se llama "Gsan"
      python gsan.py mouse      -> instala el módulo vmouse en el port de Android
      python gsan.py map        -> genera input-map.txt (para conectar vmouse)
      python gsan.py build      -> commit + push + espera Actions + baja el APK
      python gsan.py apk        -> baja el último APK
      python gsan.py all        -> rename + mouse + build
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time

REPO = os.environ.get("GSAN_REPO", os.path.expanduser("~/GtasaRewind"))
WF_NAME = "Gsan"
WF_FILE = "android.yml"
WF_PATH = os.path.join(REPO, ".github", "workflows", WF_FILE)
CPP_DIR = os.path.join(REPO, "port", "android", "app", "src", "main", "cpp")
VM_DIR = os.path.join(CPP_DIR, "vmouse")
OUT_DIR = os.path.expanduser("~/storage/downloads/gtasa")

VMOUSE_H = r'''/* vmouse.h - mouse virtual táctil + mouse físico con captura (SDL2, Android)
 *
 * Idea: UN solo cursor por software. Tanto el dedo (modo menú) como un
 * mouse Bluetooth (captura de puntero) lo mueven. El juego solo ve eventos
 * SDL_MOUSEMOTION / SDL_MOUSEBUTTON* coherentes, y el cursor del sistema
 * nunca llega a los bordes (no abre notificaciones).
 */
#ifndef VMOUSE_H
#define VMOUSE_H

#include <SDL.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Llamar UNA vez, justo después de crear la ventana.
 * (Idealmente los hints se fijan antes de crearla: ver vmouse.c) */
void VMouse_Init(SDL_Window *win);

/* 1 = menú / cursor visible (el dedo mueve el cursor).
 * 0 = juego (el dedo lo manejan el pad y los controles de siempre). */
void VMouse_SetMenuMode(int on);

/* touch: velocidad del cursor con el dedo (1.0 = 1:1, típico 1.2 - 2.0)
 * mouse: sensibilidad del mouse físico (1.0 = cruda, típico 0.3 - 1.0) */
void VMouse_SetSensitivity(float touch, float mouse);

/* Llamar para CADA evento SDL, ANTES del overlay del pad.
 * Devuelve 1 si el evento fue consumido (no pasarlo al resto);
 * 0 si hay que seguir procesándolo (puede venir modificado). */
int  VMouse_HandleEvent(SDL_Event *e);

/* Una vez por frame (mantener pulsado = arrastrar). */
void VMouse_Update(void);

/* Para dibujar el cursor encima del juego. */
int  VMouse_IsVisible(void);
void VMouse_GetPos(int *x, int *y);

#ifdef __cplusplus
}
#endif
#endif /* VMOUSE_H */
'''

VMOUSE_C = r'''/* vmouse.c - ver vmouse.h */
#include "vmouse.h"
#include <math.h>

#define VM_MOUSE_ID  ((Uint32)0x564D)  /* marca de los eventos que generamos nosotros */
#define TAP_MAX_MS   250               /* toque corto = clic izquierdo */
#define TAP_MAX_MOVE 14.0f             /* px que puede moverse el dedo y seguir siendo "toque" */
#define HOLD_MS      450               /* dedo quieto este tiempo = mantener clic (arrastrar) */

static SDL_Window *g_win;
static int   g_menu;
static float g_x, g_y;
static float g_sensTouch = 1.6f;
static float g_sensMouse = 0.6f;
static float g_remX, g_remY;           /* resto fraccional al escalar el mouse físico */

static int          g_has1, g_has2;    /* dedo principal y segundo dedo (clic derecho) */
static SDL_FingerID g_f1, g_f2;
static Uint32       g_downAt;
static float        g_moved;
static int          g_leftHeld, g_rightHeld;

static void win_size(int *w, int *h)
{
    SDL_GetWindowSize(g_win, w, h);
    if (*w < 1) *w = 1;
    if (*h < 1) *h = 1;
}

static void clamp_cursor(void)
{
    int w, h;
    win_size(&w, &h);
    if (g_x < 0) g_x = 0;
    if (g_y < 0) g_y = 0;
    if (g_x > w - 1) g_x = (float)(w - 1);
    if (g_y > h - 1) g_y = (float)(h - 1);
}

static void push_motion(float dx, float dy)
{
    SDL_Event ev;
    SDL_zero(ev);
    ev.type = SDL_MOUSEMOTION;
    ev.motion.windowID = SDL_GetWindowID(g_win);
    ev.motion.which = VM_MOUSE_ID;
    ev.motion.state = (g_leftHeld ? SDL_BUTTON_LMASK : 0) |
                      (g_rightHeld ? SDL_BUTTON_RMASK : 0);
    ev.motion.x = (Sint32)g_x;
    ev.motion.y = (Sint32)g_y;
    ev.motion.xrel = (Sint32)dx;
    ev.motion.yrel = (Sint32)dy;
    SDL_PushEvent(&ev);
}

static void push_button(Uint8 btn, int down)
{
    SDL_Event ev;
    SDL_zero(ev);
    ev.type = down ? SDL_MOUSEBUTTONDOWN : SDL_MOUSEBUTTONUP;
    ev.button.windowID = SDL_GetWindowID(g_win);
    ev.button.which = VM_MOUSE_ID;
    ev.button.button = btn;
    ev.button.state = down ? SDL_PRESSED : SDL_RELEASED;
    ev.button.clicks = 1;
    ev.button.x = (Sint32)g_x;
    ev.button.y = (Sint32)g_y;
    SDL_PushEvent(&ev);
}

static void move_cursor(float dx, float dy)
{
    g_x += dx;
    g_y += dy;
    clamp_cursor();
    push_motion(dx, dy);
}

static void release_all(void)
{
    if (g_leftHeld)  { push_button(SDL_BUTTON_LEFT, 0);  g_leftHeld = 0; }
    if (g_rightHeld) { push_button(SDL_BUTTON_RIGHT, 0); g_rightHeld = 0; }
    g_has1 = g_has2 = 0;
}

/* Escala el movimiento del mouse físico sin perder los decimales */
static void scale_rel(Sint32 *rx, Sint32 *ry)
{
    float fx = (float)*rx * g_sensMouse + g_remX;
    float fy = (float)*ry * g_sensMouse + g_remY;
    Sint32 ix = (Sint32)fx;
    Sint32 iy = (Sint32)fy;
    g_remX = fx - (float)ix;
    g_remY = fy - (float)iy;
    *rx = ix;
    *ry = iy;
}

void VMouse_Init(SDL_Window *win)
{
    int w, h;
    g_win = win;

    /* Que SDL NO convierta toques en mouse por su cuenta: el cursor es nuestro.
     * (Si puedes, pon estos dos hints antes de SDL_CreateWindow.) */
    SDL_SetHint(SDL_HINT_TOUCH_MOUSE_EVENTS, "0");
    SDL_SetHint(SDL_HINT_MOUSE_TOUCH_EVENTS, "0");

    /* Captura de puntero (Android 8+): oculta el cursor del sistema, lo deja
     * fijo y entrega movimiento relativo. Aquí se evita que el mouse
     * Bluetooth llegue a los bordes y abra notificaciones. */
    SDL_SetRelativeMouseMode(SDL_TRUE);

    win_size(&w, &h);
    g_x = w * 0.5f;
    g_y = h * 0.5f;
}

void VMouse_SetMenuMode(int on)
{
    on = on ? 1 : 0;
    if (on == g_menu) return;
    g_menu = on;
    if (!on) release_all();
}

void VMouse_SetSensitivity(float touch, float mouse)
{
    if (touch > 0.05f) g_sensTouch = touch;
    if (mouse > 0.05f) g_sensMouse = mouse;
}

int VMouse_IsVisible(void) { return g_menu; }

void VMouse_GetPos(int *x, int *y)
{
    if (x) *x = (int)g_x;
    if (y) *y = (int)g_y;
}

int VMouse_HandleEvent(SDL_Event *e)
{
    int w, h;

    switch (e->type) {

    /* ---- Mouse físico (y nuestros propios eventos) ---- */
    case SDL_MOUSEMOTION:
        if (e->motion.which == VM_MOUSE_ID) return 0;      /* ya es nuestro */
        if (g_menu) {                                       /* menú: mueve el cursor */
            Sint32 rx = e->motion.xrel, ry = e->motion.yrel;
            scale_rel(&rx, &ry);
            if (rx || ry) move_cursor((float)rx, (float)ry);
            return 1;
        }
        scale_rel(&e->motion.xrel, &e->motion.yrel);        /* juego: solo escalar */
        return 0;

    case SDL_MOUSEBUTTONDOWN:
    case SDL_MOUSEBUTTONUP:
        if (e->button.which == VM_MOUSE_ID) return 0;
        if (g_menu) {                                       /* clic en la posición del cursor */
            e->button.x = (Sint32)g_x;
            e->button.y = (Sint32)g_y;
        }
        return 0;

    /* ---- Dedo: solo en modo menú ---- */
    case SDL_FINGERDOWN:
        if (!g_menu) return 0;
        if (!g_has1) {
            g_has1 = 1; g_f1 = e->tfinger.fingerId;
            g_downAt = SDL_GetTicks(); g_moved = 0.0f;
        } else if (!g_has2 && e->tfinger.fingerId != g_f1) {
            g_has2 = 1; g_f2 = e->tfinger.fingerId;          /* 2.º dedo = clic derecho */
            push_button(SDL_BUTTON_RIGHT, 1); g_rightHeld = 1;
        }
        return 1;

    case SDL_FINGERMOTION:
        if (!g_menu) return 0;
        if (g_has1 && e->tfinger.fingerId == g_f1) {
            float dx, dy;
            win_size(&w, &h);
            dx = e->tfinger.dx * (float)w * g_sensTouch;
            dy = e->tfinger.dy * (float)h * g_sensTouch;
            g_moved += fabsf(dx) + fabsf(dy);
            move_cursor(dx, dy);
        }
        return 1;

    case SDL_FINGERUP:
        if (!g_menu) return 0;
        if (g_has2 && e->tfinger.fingerId == g_f2) {
            g_has2 = 0;
            if (g_rightHeld) { push_button(SDL_BUTTON_RIGHT, 0); g_rightHeld = 0; }
        } else if (g_has1 && e->tfinger.fingerId == g_f1) {
            g_has1 = 0;
            if (g_leftHeld) {
                push_button(SDL_BUTTON_LEFT, 0); g_leftHeld = 0;      /* fin de arrastre */
            } else if (g_moved < TAP_MAX_MOVE &&
                       SDL_GetTicks() - g_downAt < TAP_MAX_MS) {
                push_button(SDL_BUTTON_LEFT, 1);                      /* toque = clic */
                push_button(SDL_BUTTON_LEFT, 0);
            }
        }
        return 1;
    }
    return 0;
}

void VMouse_Update(void)
{
    /* Dedo quieto un rato = mantener clic izquierdo (arrastrar) */
    if (g_menu && g_has1 && !g_leftHeld && g_moved < TAP_MAX_MOVE &&
        SDL_GetTicks() - g_downAt >= HOLD_MS) {
        push_button(SDL_BUTTON_LEFT, 1);
        g_leftHeld = 1;
    }
}
'''


# ---------------------------------------------------------------- utilidades
def run(cmd, capture=False):
    """Ejecuta un comando en el repo. Devuelve (código, salida)."""
    p = subprocess.run(cmd, cwd=REPO, shell=isinstance(cmd, str),
                       stdout=subprocess.PIPE if capture else None,
                       stderr=subprocess.STDOUT if capture else None,
                       universal_newlines=True)
    return p.returncode, (p.stdout or "").strip() if capture else ""


def need_repo():
    if not os.path.isdir(os.path.join(REPO, ".git")):
        print("No encuentro el repo en %s (usa GSAN_REPO=ruta)." % REPO)
        return False
    return True


def last_run_id():
    code, out = run(["gh", "run", "list", "-w", WF_FILE, "-L", "1",
                     "--json", "databaseId", "-q", ".[0].databaseId"], True)
    return out if code == 0 and out.isdigit() else None


# ------------------------------------------------------------------ acciones
def rename_workflow():
    if not os.path.isfile(WF_PATH):
        print("No existe %s" % WF_PATH)
        return False
    with open(WF_PATH, encoding="utf-8") as f:
        txt = f.read()
    new, n = re.subn(r"^name:.*$", "name: " + WF_NAME, txt, count=1, flags=re.M)
    if n == 0:
        new = "name: %s\n%s" % (WF_NAME, txt)
    with open(WF_PATH, "w", encoding="utf-8") as f:
        f.write(new)
    print('OK: el workflow ahora se llama "%s".' % WF_NAME)
    return True


def install_mouse():
    if not os.path.isdir(CPP_DIR):
        print("No existe %s (¿estás en la v1.0.3 con port/android?)" % CPP_DIR)
        return False
    os.makedirs(VM_DIR, exist_ok=True)
    for name, body in (("vmouse.h", VMOUSE_H), ("vmouse.c", VMOUSE_C)):
        with open(os.path.join(VM_DIR, name), "w", encoding="utf-8") as f:
            f.write(body)
    print("OK: archivos copiados en port/android/.../cpp/vmouse/")

    cm = os.path.join(CPP_DIR, "CMakeLists.txt")
    with open(cm, encoding="utf-8") as f:
        txt = f.read()
    if "vmouse/vmouse.c" in txt:
        print("CMake ya incluye vmouse.")
        return True
    names = re.findall(r"add_library\(\s*([^\s)]+)", txt)
    skip = re.compile(r"sdl|openal|ogg|vorbis|ffmpeg|png|jpeg|zlib|hidapi|hid", re.I)
    cand = [n for n in names if not skip.search(n)]
    if not cand:
        print("No pude elegir el target de CMake (add_library: %s)." % names)
        print("Agrega a mano: target_sources(TU_TARGET PRIVATE vmouse/vmouse.c)")
        return False
    target = cand[0]
    shutil.copyfile(cm, cm + ".bak")
    with open(cm, "a", encoding="utf-8") as f:
        f.write("\n# --- vmouse: mouse virtual + captura de puntero ---\n"
                "target_sources(%s PRIVATE ${CMAKE_CURRENT_LIST_DIR}/vmouse/vmouse.c)\n"
                "target_include_directories(%s PRIVATE ${CMAKE_CURRENT_LIST_DIR}/vmouse)\n"
                % (target, target))
    print("OK: agregado a CMake, target '%s' (copia en CMakeLists.txt.bak)." % target)
    if len(cand) > 1:
        print("Otros targets posibles: %s" % ", ".join(cand[1:]))
    print("OJO: el módulo ya compila, pero aún no está conectado al juego.")
    print("     Siguiente botón: 'Mapa de input' y me mandas input-map.txt.")
    return True


def map_input():
    if not need_repo():
        return False
    secciones = [
        ("1. Bucle de eventos SDL", r"SDL_PollEvent|SDL_WaitEvent|SDL_PeepEvents"),
        ("2. Toques / mouse actuales",
         r"SDL_(FINGERDOWN|FINGERMOTION|FINGERUP|MOUSEMOTION|MOUSEBUTTON|GetMouseState|GetRelativeMouseState|SetRelativeMouseMode)"),
        ("3. Hints de SDL", r"SDL_SetHint|SDL_HINT_"),
        ("4. Overlay del pad", r"overlay|touchpad|PS PAD|virtual.?pad"),
        ("5. Estado de menú del juego", r"m_bMenuActive|MenuActive"),
        ("6. Sensibilidad en el launcher", r"sensitiv"),
        ("7. Ventana / fullscreen", r"SDL_CreateWindow|SDL_WINDOW_FULLSCREEN|IMMERSIVE"),
    ]
    dest = os.path.join(REPO, "input-map.txt")
    with open(dest, "w", encoding="utf-8") as out:
        for titulo, patron in secciones:
            out.write("=== %s ===\n" % titulo)
            code, txt = run(["grep", "-rniE", patron, "port/",
                             "--include=*.c", "--include=*.cpp", "--include=*.h",
                             "--include=*.java", "--include=*.kt",
                             "--exclude-dir=vmouse"], True)
            lineas = txt.splitlines()[:30]
            out.write("\n".join(lineas) + "\n\n")
    print("OK: %s" % dest)
    print("Mándame ese archivo (o una captura de: cat input-map.txt | head -80).")
    return True


def build():
    if not need_repo():
        return False
    run(["git", "add", "-A"])
    msg = input("Mensaje del commit [build]: ").strip() if sys.stdin.isatty() else ""
    run(["git", "commit", "-m", msg or "build"])
    code, _ = run(["git", "push"])
    if code != 0:
        print("Falló el push.")
        return False
    print("Subido. Esperando que arranque Actions...")
    time.sleep(8)
    rid = last_run_id()
    if not rid:
        print("No encontré la ejecución. Revisa: gh run list")
        return False
    code, _ = run(["gh", "run", "watch", rid, "--exit-status"])
    if code != 0:
        print("La compilación falló. Últimas líneas del error:")
        _, log = run(["gh", "run", "view", rid, "--log-failed"], True)
        print("\n".join(log.splitlines()[-40:]))
        return False
    return download(rid)


def download(rid=None):
    if not need_repo():
        return False
    rid = rid or last_run_id()
    if not rid:
        print("No hay ejecuciones.")
        return False
    if not os.path.isdir(os.path.dirname(OUT_DIR)):
        print("Falta acceso al almacenamiento: corre  termux-setup-storage")
        return False
    code, _ = run(["gh", "run", "download", rid, "-D", OUT_DIR])
    if code == 0:
        print("APK en Descargas/gtasa (ejecución %s)." % rid)
    return code == 0


def everything():
    return rename_workflow() and install_mouse() and build()


# --------------------------------------------------------------------- menú
ACCIONES = [
    ('Workflow -> "Gsan"', "rename", rename_workflow),
    ("Instalar mouse virtual", "mouse", install_mouse),
    ("Mapa de input", "map", map_input),
    ("Compilar (push + Actions)", "build", build),
    ("Bajar último APK", "apk", download),
    ("Todo junto", "all", everything),
]


def elegir():
    nombres = [a[0] for a in ACCIONES] + ["Salir"]
    if shutil.which("termux-dialog"):
        try:
            p = subprocess.run(["termux-dialog", "sheet", "-t", "GtasaRewind",
                                "-v", ",".join(nombres)],
                               stdout=subprocess.PIPE, universal_newlines=True)
            data = json.loads(p.stdout or "{}")
            if data.get("text") in nombres:
                return nombres.index(data["text"])
            if data.get("text") is None and "index" not in data:
                return len(nombres) - 1  # canceló
        except (ValueError, OSError):
            pass
    print()
    for i, n in enumerate(nombres, 1):
        print("  [%d] %s" % (i, n))
    try:
        return int(input("\nElige: ")) - 1
    except (ValueError, EOFError):
        return len(nombres) - 1


def main():
    if len(sys.argv) > 1:
        mapa = {a[1]: a[2] for a in ACCIONES}
        fn = mapa.get(sys.argv[1])
        if not fn:
            print("Opciones: %s" % ", ".join(mapa))
            return 2
        return 0 if fn() else 1
    while True:
        i = elegir()
        if i < 0 or i >= len(ACCIONES):
            return 0
        ACCIONES[i][2]()
        input("\n[Enter para volver al menú]")


if __name__ == "__main__":
    sys.exit(main())
