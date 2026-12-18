/* vmouse.c - ver vmouse.h */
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
