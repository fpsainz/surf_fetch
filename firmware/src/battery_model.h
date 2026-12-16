// Estimativa de consumo mostrada na página de configuração (decidido em 16/12/2026), sem
// dependência do Arduino para ser testada no PC (firmware/test/test_rotation.cpp).
//
// Os TEMPOS acordado foram medidos no log serial da placa em 16/12/2026 (relógio do PC):
//   - acordar + atualização parcial do canto + dormir: ~1,1 s;
//   - troca de tela (full refresh de ~2,1 s + boot): ~2,6 s;
//   - busca (Wi-Fi ~2,2 s + NTP + 6 GETs condicionais + full refresh): ~9 s, estimado a
//     partir de uma busca de 1 GET medida (~5 s).
// As CORRENTES não foram medidas (o cabo USB-serial não mede corrente): são valores típicos
// do ESP32-S3 (CPU ativa ~45 mA, Wi-Fi ~110 mA em média). O consumo da placa dormindo é o
// maior desconhecido (chip ~10 µA, mas regulador e outros componentes somam): SLEEP_MA é
// uma suposição. Com uma medição real, troque as constantes aqui.
#pragma once

#include "clock_mode.h"
#include "rotation.h"

namespace battery {

constexpr double CAPACITY_MAH = 3000;  // LiPo 505573 do projeto
constexpr double USABLE = 0.85;        // corte da bateria crítica + envelhecimento
constexpr double AWAKE_MA = 45;
constexpr double WIFI_MA = 110;
constexpr double SLEEP_MA = 0.5;       // suposição (não medido)
constexpr double CLOCK_WAKE_S = 1.1;
constexpr double TURN_WAKE_S = 2.6;
constexpr double FETCH_S = 9;
constexpr int FETCHES_PER_DAY = 18;    // HH:25 de 00h, 03h e 06h..21h
constexpr int NIGHT_CLEANUPS = 8;      // full refresh de 1 h (anti-ghosting) à noite, com relógio

// Trocas de tela por dia (5h30..21h59, mais a volta para a Surf hoje às 22h).
inline int turnsPerDay(int every) {
  int n = 0;
  for (int t = 0; t < 24 * 60; t++) n += rotation::isMeaningfulTurn(t / 60, t % 60, every);
  return n;
}

// mAh por dia de cada parte, para a configuração escolhida.
struct Day {
  double clock, turns, fetch, sleep;
  double total() const { return clock + turns + fetch + sleep; }
};

inline Day perDay(ClockMode mode, bool nightEvery5, int every) {
  Day d;
  const int clockWakes = mode == NO_CLOCK ? 0 : clockmode::wakesPerDay(mode, nightEvery5, every);
  d.clock = clockWakes * CLOCK_WAKE_S * AWAKE_MA / 3600.0;
  const int fulls = turnsPerDay(every) + (mode == NO_CLOCK ? 0 : NIGHT_CLEANUPS);
  d.turns = fulls * TURN_WAKE_S * AWAKE_MA / 3600.0;
  d.fetch = FETCHES_PER_DAY * FETCH_S * WIFI_MA / 3600.0;
  d.sleep = 24 * SLEEP_MA;
  return d;
}

inline double days(const Day &d) { return CAPACITY_MAH * USABLE / d.total(); }

}  // namespace battery
