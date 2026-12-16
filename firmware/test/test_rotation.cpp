// Testes de firmware/src/rotation.h, clock_mode.h e battery_model.h no PC (sem placa). Rodados por
// tests/test_firmware_freshness.py; à mão:
//   g++ -std=c++17 -Wall -Wextra -Werror -Ifirmware/src firmware/test/test_rotation.cpp -o /tmp/t && /tmp/t
#include <stdio.h>

#include "battery_model.h"
#include "clock_mode.h"
#include "rotation.h"

using rotation::screenAt;

static int failures = 0;
#define CHECK_EQ(a, b)                                                                     \
  do {                                                                                     \
    long long va = (long long)(a), vb = (long long)(b);                                    \
    if (va != vb) {                                                                        \
      printf("FAIL %s:%d: %s == %lld, esperado %lld\n", __FILE__, __LINE__, #a, va, vb); \
      failures++;                                                                          \
    }                                                                                      \
  } while (0)

static const int N = 3;  // forecast, forecast_14d, weather

static void test_default_30_min_from_5h30() {
  CHECK_EQ(screenAt(5, 30, 30, N), 0);  // começa em "Surf hoje"
  CHECK_EQ(screenAt(6, 0, 30, N), 1);   // 14 dias
  CHECK_EQ(screenAt(6, 30, 30, N), 2);  // Tempo
  CHECK_EQ(screenAt(7, 0, 30, N), 0);
  CHECK_EQ(screenAt(6, 15, 30, N), -1);
  CHECK_EQ(screenAt(21, 30, 30, N), 32 % 3);
}

// A chave muda exatamente nos minutos de troca, e a tela dela é a de screenAt().
static void test_turn_key_matches_screen_at() {
  const int everies[] = {10, 15, 20, 30, 60};
  for (int every : everies) {
    int prev = rotation::turnKey(23, 59, every);
    for (int t = 0; t < 24 * 60; t++) {
      const int h = t / 60, m = t % 60;
      const int k = rotation::turnKey(h, m, every);
      const int s = screenAt(h, m, every, N);
      CHECK_EQ(k != prev, s >= 0);  // muda só numa troca
      if (s >= 0) CHECK_EQ(rotation::screenOfKey(k, N), s);
      prev = k;
    }
  }
}

static void test_late_wake_still_turns() {
  // acordou às 10h31 em vez de 10h30: a chave já é a da troca das 10h30 (14 dias)
  CHECK_EQ(rotation::turnKey(10, 31, 30), rotation::turnKey(10, 30, 30));
  CHECK_EQ(rotation::screenOfKey(rotation::turnKey(10, 31, 30), N), 1);
  CHECK_EQ(rotation::screenOfKey(rotation::turnKey(23, 10, 30), N), 0);  // noite: Surf hoje
  CHECK_EQ(rotation::turnKey(22, 0, 60) != rotation::turnKey(21, 59, 60), true);  // 22h é troca
}

static void test_other_intervals() {
  CHECK_EQ(screenAt(5, 40, 10, N), 1);
  CHECK_EQ(screenAt(5, 50, 20, N), 1);
  CHECK_EQ(screenAt(6, 0, 20, N), -1);  // de 20 em 20 a partir das 5h30: :10, :30, :50
  CHECK_EQ(screenAt(6, 10, 20, N), 2);
  CHECK_EQ(screenAt(6, 30, 60, N), 1);
  CHECK_EQ(screenAt(7, 0, 60, N), -1);
  CHECK_EQ(screenAt(6, 0, 25, N), screenAt(6, 0, 30, N));  // fora das opções: padrão 30
}

static void test_download_minute_is_never_a_turn() {
  // A busca acorda às HH:25; uma troca no mesmo minuto misturaria os dois.
  for (int every : rotation::OPTIONS_MIN)
    for (int h = 0; h < 24; h++) CHECK_EQ(screenAt(h, 25, every, N), -1);
}

static void test_night_shows_surf_hoje() {
  for (int every : rotation::OPTIONS_MIN) {
    CHECK_EQ(screenAt(22, 0, every, N), 0);  // 22h: volta para a Surf hoje
    CHECK_EQ(screenAt(5, 30, every, N), 0);  // 5h30: a rotação recomeça nela
  }
  CHECK_EQ(screenAt(23, 30, 30, N), 0);  // trocas da noite mantêm a Surf hoje
  CHECK_EQ(screenAt(0, 0, 30, N), 0);
  CHECK_EQ(screenAt(5, 0, 30, N), 0);
  CHECK_EQ(screenAt(23, 15, 30, N), -1);
}

static void test_15_min_option() {
  CHECK_EQ(screenAt(5, 45, 15, N), 1);
  CHECK_EQ(screenAt(6, 0, 15, N), 2);
  CHECK_EQ(screenAt(6, 15, 15, N), 0);
}

static void test_clock_wakes() {
  using namespace clockmode;
  CHECK_EQ(wakesPerDay(CLOCK_EVERY_MINUTE, false, 30), 1440);
  CHECK_EQ(wakesPerDay(CLOCK_EVERY_5_MIN, false, 30), 288);
  // 5 em 5 min à noite (22h00..5h29 = 450 min -> 90 acordadas) + 990 min de dia
  CHECK_EQ(wakesPerDay(CLOCK_EVERY_MINUTE, true, 30), 990 + 90);
  CHECK_EQ(wantsWake(23, 7, CLOCK_EVERY_MINUTE, true, 30), false);
  CHECK_EQ(wantsWake(23, 10, CLOCK_EVERY_MINUTE, true, 30), true);
  CHECK_EQ(wantsWake(5, 31, CLOCK_EVERY_MINUTE, true, 30), true);  // dia de novo
  // Sem relógio: só as trocas que mudam a tela (dia, 22h00 e 5h30)
  CHECK_EQ(wantsWake(6, 0, NO_CLOCK, false, 30), true);
  CHECK_EQ(wantsWake(6, 1, NO_CLOCK, false, 30), false);
  CHECK_EQ(wantsWake(22, 0, NO_CLOCK, false, 30), true);
  CHECK_EQ(wantsWake(23, 30, NO_CLOCK, false, 30), false);
  CHECK_EQ(wantsWake(5, 30, NO_CLOCK, false, 30), true);
  // Toda troca do dia cai num minuto em que o relógio de 5 em 5 min já acorda.
  for (int every : rotation::OPTIONS_MIN)
    for (int t = 0; t < 1440; t++)
      if (rotation::isMeaningfulTurn(t / 60, t % 60, every))
        CHECK_EQ(wantsWake(t / 60, t % 60, CLOCK_EVERY_5_MIN, false, every), true);
}

static void test_battery_model_orders_options() {
  using battery::days;
  using battery::perDay;
  CHECK_EQ(battery::turnsPerDay(30), 34);  // 5h30..21h30 (33) + 22h00
  CHECK_EQ(battery::turnsPerDay(60), 18);
  double minute = days(perDay(CLOCK_EVERY_MINUTE, false, 30));
  double night5 = days(perDay(CLOCK_EVERY_MINUTE, true, 30));
  double five = days(perDay(CLOCK_EVERY_5_MIN, false, 30));
  double none = days(perDay(NO_CLOCK, false, 30));
  CHECK_EQ(minute < night5 && night5 < five && five < none, true);
  CHECK_EQ(days(perDay(CLOCK_EVERY_5_MIN, false, 10)) < five, true);  // trocar mais gasta mais
  printf("estimativa (dias): 1 min %.0f, 1 min + noite 5 %.0f, 5 min %.0f, sem relogio %.0f\n",
         minute, night5, five, none);
}

static void test_bad_input() {
  CHECK_EQ(screenAt(9, 60, 30, N), -1);
  CHECK_EQ(screenAt(24, 0, 30, N), -1);
  CHECK_EQ(screenAt(9, 0, 30, 0), -1);
}

int main() {
  test_default_30_min_from_5h30();
  test_turn_key_matches_screen_at();
  test_late_wake_still_turns();
  test_other_intervals();
  test_download_minute_is_never_a_turn();
  test_night_shows_surf_hoje();
  test_15_min_option();
  test_clock_wakes();
  test_battery_model_orders_options();
  test_bad_input();
  if (failures) {
    printf("%d falha(s)\n", failures);
    return 1;
  }
  printf("OK\n");
  return 0;
}
