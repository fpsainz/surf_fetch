# Telas aprovadas

A referência visual do que o usuário aprovou. Toda mudança de tela deve ser comparada com
estas imagens. As decisões por trás de cada detalhe estão em [`../decisoes.md`](../decisoes.md).

| Arquivo | Tela | `.bin` |
|---|---|---|
| `surf-hoje.png` | Surf hoje | `forecast.bin` |
| `surf-14d.png` | Surf 14 dias | `forecast_14d.bin` |
| `tempo.png` | Tempo | `weather.bin` |

Cada imagem tem dois quadros: os dados reais das fixtures de teste (15/12/2026, mar fraco) e
um dia bom **simulado**, com alerta de swell. O canto do relógio e do status é desenhado pelo
simulador do firmware (`.claude/skills/epaper-screens/scripts/firmware_overlay.py`), como no
aparelho.

Para gerar de novo, depois de uma mudança aprovada:

```bash
.venv/bin/python .claude/skills/epaper-screens/scripts/approved.py
```
