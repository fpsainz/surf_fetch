---
name: epaper-screens
description: Design, redesign, review or tweak the surf_fetch e-paper screens (CrowPanel 5.79", 792x272, 1-bit) — "Surf hoje" (forecast.bin), "Surf 14 dias" (forecast_14d.bin) and "Tempo" (weather.bin). Use it whenever the task touches surf/render_html.py layout, templates/screens.css, templates/base.html, fonts or icons of the screens, layout mockups/proposals, how data is presented on the device, or the firmware-drawn areas (clock, Wi-Fi, battery), even if the user just says "a tela", "layout", "deixar mais bonito" or sends a reference image.
---

# Telas do surf_fetch (e-paper 792×272, 1-bit)

As telas são o produto: o usuário olha para o aparelho de manhã e decide se vai surfar.
Três rodadas de mockups (dezembro/2026) foram recusadas como "nenhuma está bonita", inclusive
as copiadas das referências dele. O motivo comum: tudo tinha o mesmo peso, havia um número em
cada coluna, blocos pretos pesados, tracejados e pontilhados em toda parte, rótulos de 9–10 px.
Beleza aqui vem de **hierarquia, respiro e consistência**, não de quanto dado cabe.

## Antes de desenhar, leia

1. `references/brief.md` — a pergunta de cada tela e as informações primárias, secundárias e
   terciárias, com o que existe no `forecast.json` e o que ainda falta.
2. `references/design-system.md` — limites do painel (medidos), escala tipográfica, grade,
   fontes e ícones instalados, imagens, contrato com o firmware.

## Processo

1. **Briefing primeiro.** Para a tela em questão, escreva em 3 linhas: a pergunta, o herói
   (uma só coisa que se lê a 1–2 m), as 3–4 secundárias. Tudo o mais é terciário ou sai.
2. **Esboço na grade de 8 px** (caixas e tamanhos, sem detalhe), antes de escrever CSS.
   Decida onde fica o respiro: pelo menos ~30 % da tela sem tinta.
3. **Renderize com o pipeline real** (`surf/render_html.py`) ou um HTML de mockup usando a
   mesma `templates/base.html` — assim fontes, limiar e 1-bit são os do aparelho.
   `scripts/preview.py` gera uma folha com as 3 telas, em 1× e 2×, para o dia real das
   fixtures e um dia bom simulado (cenários: mar flat, dia bom, alerta, sem tempo).
   O `.bin` deixa em branco o canto do firmware; para a prévia ficar como no aparelho, passe o
   frame por `scripts/firmware_overlay.py::overlay` (hora, data, Wi-Fi/sync e bateria com as
   fontes reais do firmware). Mostrar ao usuário sem o relógio parece um defeito.
4. **Olhe a imagem e critique** com a rubrica abaixo; corrija; repita. Depois peça ao agente
   `epaper-design-critic` uma crítica independente do PNG (ele não viu o seu raciocínio).
5. **Mostre ao usuário no máximo 2 direções bem acabadas**, nunca lotes de variações medianas.
   Dados simulados ficam escritos na própria imagem ("dia bom simulado").
6. **Valide no aparelho**: grave e peça uma foto. O PNG não mostra fantasma, contraste real do
   e-paper nem a distância de leitura.

## Rubrica (use para criticar cada render)

- **Herói**: em 1 s, a 1,5 m, dá para responder a pergunta da tela?
- **Hierarquia**: no máximo 3 níveis de peso visível; só um destaque invertido (preto).
- **Respiro**: margens ≥ 12 px, gutter ≥ 16 px, nenhum texto encostando em linha ou borda.
- **Alinhamento**: tudo em grade de 8 px; colunas e linhas de base batem entre blocos.
- **Rótulos seletivos**: número só no agora, no extremo e no que importa; o resto é forma.
- **Legibilidade 1-bit**: nenhum texto < 12 px (exceto rótulo em CAIXA ALTA bold 11 px com
  espaçamento), traços ≥ 1,5 px, nada de cinza/pontilhado atrás de texto.
- **Consistência**: mesma escala tipográfica, ícones da mesma família e estilo nas 3 telas.
- **Contrato**: áreas do firmware livres (ver design-system), sem colisões, sem overflow.

## Evite (já recusado)

Número em todas as colunas; barra preta grossa em toda coluna; tracejado/pontilhado como
decoração; tabela com 4+ linhas de "CHAVE: valor"; bússola decorativa sem função clara;
duas escalas no mesmo gráfico; texto de 9–10 px; ícones de traço fino (Meteocons line somem no
limiar); foto pontilhada do mar (vira ruído — ver design-system).

## Depois de mudar o layout

`UPDATE_GOLDEN=1 .venv/bin/python -m pytest tests/test_render_html.py -k golden` atualiza as
imagens de referência; rode a suíte inteira; atualize README.md (seção das telas) e, se mexer em
área do firmware, `firmware/README.md` e `firmware/src/main.cpp`.

Quando o usuário aprovar ou recusar algo, registre em `docs/decisoes.md` no mesmo turno. Se a
tela aprovada mudou, regrave `docs/telas/` com `scripts/approved.py`. Antes de começar,
compare com essas imagens e leia as decisões: não repita propostas já recusadas.
