// Testes de firmware/src/freshness.h no PC (sem placa). Rodados por
// tests/test_firmware_freshness.py; à mão:
//   g++ -std=c++17 -Wall -Wextra -Werror -Ifirmware/src firmware/test/test_freshness.cpp -o /tmp/t && /tmp/t
#include <stdio.h>
#include <time.h>

#include "freshness.h"

using namespace freshness;

static int failures = 0;
#define CHECK_EQ(a, b)                                                                     \
  do {                                                                                     \
    long long va = (long long)(a), vb = (long long)(b);                                    \
    if (va != vb) {                                                                        \
      printf("FAIL %s:%d: %s == %lld, esperado %lld\n", __FILE__, __LINE__, #a, va, vb); \
      failures++;                                                                          \
    }                                                                                      \
  } while (0)

static const int64_t MIN = 60;
// 2026-12-15 11:25:00 UTC = 08:25 em Brasília: um slot de publicação.
static const int64_t SLOT = 1797333900;

static void test_parse_http_date() {
  CHECK_EQ(parseHttpDate("Tue, 15 Dec 2026 08:44:18 GMT"), 1797324258);
  CHECK_EQ(parseHttpDate("Thu, 01 Jan 1970 00:00:00 GMT"), 0);
  CHECK_EQ(parseHttpDate("Sun, 06 Nov 1994 08:49:37 GMT"), 784111777);  // exemplo da RFC
  CHECK_EQ(parseHttpDate("Thu, 29 Feb 2024 23:59:59 GMT"), 1709251199);  // bissexto
  CHECK_EQ(parseHttpDate("Fri, 01 Mar 2024 00:00:00 GMT"), 1709251200);
  CHECK_EQ(parseHttpDate("Sun, 07 Feb 2106 06:28:15 GMT"), 4294967295LL);  // limite uint32
  // Formatos que não são IMF-fixdate ou estão truncados: desconhecido.
  CHECK_EQ(parseHttpDate(""), 0);
  CHECK_EQ(parseHttpDate(nullptr), 0);
  CHECK_EQ(parseHttpDate("15 Dec 2026 08:44:18 GMT"), 0);
  CHECK_EQ(parseHttpDate("Tue, 15 Dez 2026 08:44:18 GMT"), 0);
  CHECK_EQ(parseHttpDate("Tue, 15 ecJ 2026 08:44:18 GMT"), 0);
  CHECK_EQ(parseHttpDate("Tue, 15 Dec 2026 08:44:18 BRT"), 0);
  CHECK_EQ(parseHttpDate("Tue, 15 Dec 2026 08:44 GMT"), 0);
  CHECK_EQ(parseHttpDate("Tue, 15 Dec 2026 25:44:18 GMT"), 0);
  CHECK_EQ(parseHttpDate("Tue, 15 Dec 2026 -5:-1:-1 GMT"), 0);  // negativos
  CHECK_EQ(parseHttpDate("Tue, 15 Dec 2026 08:-4:18 GMT"), 0);
  CHECK_EQ(parseHttpDate("Tuesday, 15-Dec-26 08:44:18 GMT"), 0);  // RFC 850: não usado
}

static void test_days_from_civil_matches_libc() {
  // Confere a conta contra o timegm da libc do PC num dia por mês de 1970 a 2105.
  for (int y = 1970; y < 2106; y++) {
    for (int m = 1; m <= 12; m++) {
      struct tm t = {};
      t.tm_year = y - 1900;
      t.tm_mon = m - 1;
      t.tm_mday = 28;
      CHECK_EQ(daysFromCivil(y, m, 28) * 86400, (int64_t)timegm(&t));
    }
  }
}

static void test_not_checked_since_slot_is_due_now() {
  CHECK_EQ(nextCheckDue(SLOT, 0, 0), SLOT);
  CHECK_EQ(nextCheckDue(SLOT, SLOT - 1, SLOT - 5 * MIN), SLOT);
}

static void test_published_this_hour_is_fresh_until_next_slot() {
  CHECK_EQ(nextCheckDue(SLOT, SLOT, SLOT - 10 * MIN), 0);  // exatamente HH:15
  CHECK_EQ(nextCheckDue(SLOT, SLOT, SLOT - 4 * MIN), 0);   // deploy às HH:21
  CHECK_EQ(nextCheckDue(SLOT, SLOT + 15 * MIN, SLOT + 10 * MIN), 0);
}

static void test_unknown_last_modified_keeps_old_behaviour() {
  CHECK_EQ(nextCheckDue(SLOT, SLOT, 0), 0);
}

static void test_stale_copy_retries_at_40_and_55() {
  const int64_t old = SLOT - 70 * MIN;  // publicação da hora anterior (HH-1:15)
  CHECK_EQ(nextCheckDue(SLOT, SLOT, old), SLOT + 15 * MIN);                 // :25 -> :40
  CHECK_EQ(nextCheckDue(SLOT, SLOT + 15 * MIN, old), SLOT + 30 * MIN);      // :40 -> :55
  CHECK_EQ(nextCheckDue(SLOT, SLOT + 30 * MIN, old), 0);                    // :55 -> próximo slot
  CHECK_EQ(nextCheckDue(SLOT, SLOT + 45 * MIN, old), 0);
  CHECK_EQ(nextCheckDue(SLOT, SLOT - 10 * MIN - 1, SLOT - 10 * MIN - 1), SLOT);
  CHECK_EQ(nextCheckDue(SLOT, SLOT, SLOT - 10 * MIN - 1), SLOT + 15 * MIN);  // 1 s antes de HH:15
}

static void test_early_rtc_wake_counts_as_the_retry() {
  const int64_t old = SLOT - 70 * MIN;
  // Acordou às :38 para a tentativa das :40: conta como ela, a próxima é :55.
  CHECK_EQ(nextCheckDue(SLOT, SLOT + 13 * MIN, old), SLOT + 30 * MIN);
  // Às :37 (3 min antes) ainda não conta: a das :40 continua pendente.
  CHECK_EQ(nextCheckDue(SLOT, SLOT + 12 * MIN, old), SLOT + 15 * MIN);
  CHECK_EQ(nextCheckDue(SLOT, SLOT + 28 * MIN, old), 0);
}

static void test_retry_that_finds_new_file_stops_retrying() {
  // Às :40 veio a versão nova (deploy às :32): em dia até o próximo slot.
  CHECK_EQ(nextCheckDue(SLOT, SLOT + 15 * MIN, SLOT + 7 * MIN), 0);
}

int main() {
  test_parse_http_date();
  test_days_from_civil_matches_libc();
  test_not_checked_since_slot_is_due_now();
  test_published_this_hour_is_fresh_until_next_slot();
  test_unknown_last_modified_keeps_old_behaviour();
  test_stale_copy_retries_at_40_and_55();
  test_early_rtc_wake_counts_as_the_retry();
  test_retry_that_finds_new_file_stops_retrying();
  if (failures) {
    printf("%d falha(s)\n", failures);
    return 1;
  }
  printf("OK\n");
  return 0;
}
