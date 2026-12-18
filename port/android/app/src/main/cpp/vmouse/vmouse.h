/* vmouse.h - mouse virtual táctil + mouse físico con captura (SDL2, Android)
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
