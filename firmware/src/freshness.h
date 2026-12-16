// Quando uma tela em cache precisa ser conferida de novo no servidor.
//
// Sem Arduino nem ESP-IDF: compila também no PC, onde tests/test_firmware_freshness.py
// testa estas funções com g++ (firmware/test/test_freshness.cpp).
#pragma once

#include <stdint.h>
#include <stdio.h>
#include <string.h>

namespace freshness {

// A Action começa às HH:15 e o deploy no Pages termina alguns minutos depois; o firmware
// confere às HH:25 (o "slot"). Um arquivo com Last-Modified anterior a slot - 10 min
// (HH:15) é da publicação anterior: a desta hora atrasou (fila do cron do GitHub, testes,
// deploy ou o CDN, que guarda o arquivo por ~10 min).
constexpr int64_t PUBLISH_LEAD_S = 10 * 60;
// Nesse caso, novas tentativas às HH:40 e HH:55; depois, só no próximo slot.
constexpr int64_t RETRY_OFFSETS_S[] = {15 * 60, 30 * 60};
// O RTC do deep sleep pode acordar um pouco antes: uma conferência até 2 min antes de
// uma tentativa já conta como ela (não acorda de novo 1 min depois só para repetir).
constexpr int64_t RETRY_EARLY_S = 2 * 60;

// Dias desde 1970-01-01 de uma data do calendário gregoriano (H. Hinnant, days_from_civil).
inline int64_t daysFromCivil(int64_t y, unsigned m, unsigned d) {
  y -= m <= 2;
  const int64_t era = (y >= 0 ? y : y - 399) / 400;
  const unsigned yoe = (unsigned)(y - era * 400);
  const unsigned doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1;
  const unsigned doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
  return era * 146097 + (int64_t)doe - 719468;
}

// Data HTTP (RFC 9110, IMF-fixdate): "Tue, 15 Dec 2026 08:44:18 GMT" -> unix time (UTC).
// Devolve 0 se não reconhecer o formato; quem chama trata 0 como "desconhecido".
inline int64_t parseHttpDate(const char *s) {
  if (!s) return 0;
  const char *p = strchr(s, ',');
  if (!p) return 0;
  int d = 0, y = 0, hh = 0, mm = 0, ss = 0;
  char mon[4] = {0}, zone[4] = {0};
  if (sscanf(p + 1, " %2d %3s %4d %2d:%2d:%2d %3s", &d, mon, &y, &hh, &mm, &ss, zone) != 7)
    return 0;
  if (strcmp(zone, "GMT") != 0) return 0;
  static const char *MONTHS = "JanFebMarAprMayJunJulAugSepOctNovDec";
  const char *f = strlen(mon) == 3 ? strstr(MONTHS, mon) : nullptr;
  if (!f || (f - MONTHS) % 3 != 0) return 0;
  const unsigned m = (unsigned)((f - MONTHS) / 3 + 1);
  if (y < 1970 || d < 1 || d > 31 || hh < 0 || hh > 23 || mm < 0 || mm > 59 || ss < 0 || ss > 60)
    return 0;
  return daysFromCivil(y, m, (unsigned)d) * 86400 + hh * 3600 + mm * 60 + ss;
}

// Quando a cópia de uma tela deve ser conferida de novo.
//   slot:    último HH:25 de publicação já passado
//   checked: última conferência com sucesso (200 ou 304); 0 = nunca
//   lastMod: Last-Modified dessa cópia; 0 = desconhecido (servidor não mandou)
// Devolve o instante da próxima conferência (<= agora: conferir já), ou 0 se a cópia
// está em dia até o próximo slot. Sem Last-Modified vale o comportamento antigo: uma
// conferência depois do slot basta.
inline int64_t nextCheckDue(int64_t slot, int64_t checked, int64_t lastMod) {
  if (checked < slot) return slot;
  if (lastMod <= 0 || lastMod >= slot - PUBLISH_LEAD_S) return 0;
  for (int64_t off : RETRY_OFFSETS_S) {
    if (checked < slot + off - RETRY_EARLY_S) return slot + off;
  }
  return 0;
}

}  // namespace freshness
