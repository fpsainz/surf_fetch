// Gerado por firmware/tools/make_spots_list.py a partir do spots.json. Não edite à mão.
// Picos que a página de configuração (celular) oferece; a chave é a pasta no Pages.
#pragma once

struct SpotInfo {
  const char *key;
  const char *name;
  const char *region;
};

static const SpotInfo ALL_SPOTS[] = {
    {"quebra-mar", "Quebra-Mar", "Baixada e Guarujá"},
    {"morro-do-maluf", "Morro do Maluf", "Baixada e Guarujá"},
    {"sao-vicente-itarare", "Itararé", "Baixada e Guarujá"},
    {"guaruja-tombo", "Tombo", "Baixada e Guarujá"},
    {"guaruja-asturias", "Astúrias", "Baixada e Guarujá"},
    {"guaruja-pitangueiras", "Pitangueiras", "Baixada e Guarujá"},
    {"guaruja-enseada", "Enseada", "Baixada e Guarujá"},
    {"guaruja-pernambuco", "Pernambuco", "Baixada e Guarujá"},
    {"peruibe-guarau", "Guaraú", "Litoral Sul"},
    {"itanhaem-praia-dos-sonhos", "Praia dos Sonhos", "Litoral Sul"},
    {"itanhaem-cibratel", "Cibratel", "Litoral Sul"},
    {"mongagua", "Mongaguá", "Litoral Sul"},
    {"praia-grande-canto-do-forte", "Canto do Forte", "Litoral Sul"},
    {"bertioga-riviera", "Riviera de São Lourenço", "Bertioga e São Sebastião"},
    {"boraceia", "Boraceia", "Bertioga e São Sebastião"},
    {"juquehy", "Juquehy", "Bertioga e São Sebastião"},
    {"barra-do-sahy", "Barra do Sahy", "Bertioga e São Sebastião"},
    {"baleia", "Baleia", "Bertioga e São Sebastião"},
    {"camburi", "Camburi", "Bertioga e São Sebastião"},
    {"boicucanga", "Boiçucanga", "Bertioga e São Sebastião"},
    {"maresias", "Maresias", "Bertioga e São Sebastião"},
    {"pauba", "Paúba", "Bertioga e São Sebastião"},
    {"guaeca", "Guaecá", "Bertioga e São Sebastião"},
    {"ubatuba-maranduba", "Maranduba", "Ubatuba"},
    {"ubatuba-sape", "Sapê", "Ubatuba"},
    {"ubatuba-toninhas", "Toninhas", "Ubatuba"},
    {"ubatuba-praia-grande", "Praia Grande (Ubatuba)", "Ubatuba"},
    {"itamambuca", "Itamambuca", "Ubatuba"},
    {"ubatuba-vermelha-do-norte", "Vermelha do Norte", "Ubatuba"},
    {"ubatuba-felix", "Félix", "Ubatuba"},
};
constexpr int N_ALL_SPOTS = sizeof(ALL_SPOTS) / sizeof(ALL_SPOTS[0]);
