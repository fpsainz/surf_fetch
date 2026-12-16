// Relógio do canto (escolhido no celular, decidido em 16/12/2026), sem dependência do
// Arduino para ser testado no PC (firmware/test/test_rotation.cpp).
//
//   EVERY_MINUTE: a hora muda a cada minuto (padrão). Opção "5 em 5 min à noite": das 22h
//                 às 5h29 o canto só muda nos minutos múltiplos de 5.
//   EVERY_5_MIN:  o canto muda nos minutos múltiplos de 5, o dia todo.
//   NO_CLOCK:     o canto mostra só a data, o Wi-Fi com a hora do último sync e a bateria;
//                 a placa só acorda para trocar a tela e para baixar.
#pragma once
#include <stdint.h>

#include "rotation.h"

enum ClockMode : uint8_t { CLOCK_EVERY_MINUTE = 0, CLOCK_EVERY_5_MIN = 1, NO_CLOCK = 2 };

namespace clockmode {

inline bool valid(int m) { return m >= CLOCK_EVERY_MINUTE && m <= NO_CLOCK; }

inline bool isNight(int hour, int min) {
  const int t = hour * 60 + min;
  return t >= rotation::NIGHT_START_MIN || t < rotation::DAY_START_MIN;
}

// O relógio pede para acordar neste minuto (hora local)? Não inclui as buscas (HH:25,
// :40, :55), que o firmware agenda à parte.
inline bool wantsWake(int hour, int min, ClockMode mode, bool nightEvery5, int every) {
  switch (mode) {
    case CLOCK_EVERY_MINUTE:
      return !(nightEvery5 && isNight(hour, min)) || min % 5 == 0;
    case CLOCK_EVERY_5_MIN:
      return min % 5 == 0;  // as trocas da rotação (a partir de 5h30) também são múltiplos de 5
    case NO_CLOCK:
    default:
      return rotation::isMeaningfulTurn(hour, min, every);
  }
}

// Acordadas do relógio por dia (para a estimativa de bateria).
inline int wakesPerDay(ClockMode mode, bool nightEvery5, int every) {
  int n = 0;
  for (int t = 0; t < 24 * 60; t++) n += wantsWake(t / 60, t % 60, mode, nightEvery5, every);
  return n;
}

}  // namespace clockmode
