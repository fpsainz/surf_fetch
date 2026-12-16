#include "panel_config.h"

#include <Preferences.h>

int spotIndex(const String &key) {
  for (int i = 0; i < N_ALL_SPOTS; i++)
    if (key == ALL_SPOTS[i].key) return i;
  return -1;
}

PanelConfig loadPanelConfig() {
  PanelConfig cfg, def;
  Preferences p;
  if (!p.begin("panel", true)) return cfg;  // namespace ainda não existe: padrão
  for (int i = 0; i < 2; i++) {
    String k = p.getString(i ? "spot1" : "spot0", def.spot[i]);
    if (spotIndex(k) >= 0) cfg.spot[i] = k;
  }
  int every = p.getUChar("every", def.everyMin);
  if (rotation::validEvery(every)) cfg.everyMin = every;
  int clock = p.getUChar("clock", def.clock);
  if (clockmode::valid(clock)) cfg.clock = (ClockMode)clock;
  cfg.nightEvery5 = p.getBool("night5", def.nightEvery5);
  p.end();
  if (cfg.spot[0] == cfg.spot[1]) cfg.spot[1] = cfg.spot[0] == def.spot[1] ? def.spot[0] : def.spot[1];
  return cfg;
}

bool savePanelConfig(const PanelConfig &cfg) {
  if (spotIndex(cfg.spot[0]) < 0 || spotIndex(cfg.spot[1]) < 0 || cfg.spot[0] == cfg.spot[1] ||
      !rotation::validEvery(cfg.everyMin) || !clockmode::valid(cfg.clock))
    return false;
  Preferences p;
  if (!p.begin("panel", false)) return false;
  bool ok = p.putString("spot0", cfg.spot[0]) == cfg.spot[0].length() &&
            p.putString("spot1", cfg.spot[1]) == cfg.spot[1].length() &&
            p.putUChar("every", (uint8_t)cfg.everyMin) == 1 &&
            p.putUChar("clock", (uint8_t)cfg.clock) == 1 && p.putBool("night5", cfg.nightEvery5) == 1;
  p.end();
  return ok;
}
