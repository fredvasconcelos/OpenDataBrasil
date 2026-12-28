// Ícones e cores dos temas (Design System ODBr v2.3 · Início, Sobre os dados).
// Ícones: Font Awesome Free 6.7.2, sólido (ADR-0039). Cores: famílias em tokens.css
// (--odbr-theme-<família>-band | icon-bg | icon | border), claro e dark.
// O tema é reconhecido pelo rótulo (sem acentos/maiúsculas). Se o catálogo tiver theme_id
// estável, acrescente-o em THEME_BY_ID; tema desconhecido usa o ícone genérico e 'cinza'.

import type { CSSProperties } from "react";

import { FA, FA_ASSUNTOS, MATERIAL, type FaDef } from "@/lib/faIcons";

export type ThemeFamily = "azul" | "verde" | "ocre" | "petroleo" | "roxo" | "laranja" | "magenta" | "ardosia" | "cinza";

// Ícones dos temas: Font Awesome Free (ADR-0039). Os nomes curtos continuam os mesmos.
export const THEME_ICONS = {
  pessoas: FA.pessoas, registro: FA.registro, casa: FA.casa, gota: FA.gota, educacao: FA.educacao,
  trabalho: FA.trabalho, saude: FA.saude, consumo: FA.consumo, tecnologia: FA.tecnologia,
  seguranca: FA.seguranca, agro: FA.agro, industria: FA.industria, construcao: FA.construcao,
  comercio: FA.comercio, servicos: FA.servicos, empresas: FA.empresas, precos: FA.precos,
  contas: FA.contasNacionais, ambiente: FA.ambiente, gestao: FA.gestao, generico: FA.generico,
  // Reaproveitados de outros blocos do DS quando servem ao assunto.
  energia: FA.energia, transporte: FA.transporte, urbanismo: FA.urbanismo, organizacaoAgraria: FA.organizacaoAgraria,
  ciencia: FA.ciencia, judiciaria: FA.judiciaria, cidadania: FA.cidadania, encargos: FA.encargos,
  recebimento: FA.recebimento, entidade: FA.entidade, assistencia: FA.assistencia, previdencia: FA.previdencia,
  pessoaCnpj: FA.pessoaCnpj, internacional: FA.internacional, transferencia: FA.contas,
  ...FA_ASSUNTOS,
  ...MATERIAL,
} satisfies Record<string, FaDef>;

export type ThemeIconName = keyof typeof THEME_ICONS;

export interface ThemeVisual {
  family: ThemeFamily;
  icon: ThemeIconName;
}

/**
 * Os 20 macrotemas (configs/catalog/assunto-macrotema.toml, ADR-0050): id, rótulo, família e ícone.
 * Fonte única das duas buscas (por id e por rótulo). Critério das famílias: DS, seção 8, "Cores dos temas".
 */
export const MACROTEMAS: ReadonlyArray<readonly [id: string, label: string, family: ThemeFamily, icon: ThemeIconName]> = [
  ["populacao", "População e demografia", "azul", "pessoas"],
  ["registro_civil", "Registro civil", "roxo", "registro"],
  ["domicilios", "Domicílios e famílias", "azul", "casa"],
  ["saneamento", "Saneamento básico", "petroleo", "gota"],
  ["educacao", "Educação", "roxo", "educacao"],
  ["trabalho", "Trabalho e rendimento", "laranja", "trabalho"],
  ["saude", "Saúde", "magenta", "saude"],
  ["consumo", "Consumo e orçamentos familiares", "ocre", "consumo"],
  ["tecnologia", "Tecnologia e comunicação", "azul", "tecnologia"],
  ["seguranca", "Segurança e vitimização", "ardosia", "seguranca"],
  ["agro", "Agropecuária", "verde", "agro"],
  ["industria", "Indústria", "ardosia", "industria"],
  ["construcao", "Construção", "laranja", "construcao"],
  ["comercio", "Comércio", "roxo", "comercio"],
  ["servicos", "Serviços", "ocre", "servicos"],
  ["empresas", "Empresas e organizações", "laranja", "empresas"],
  ["precos", "Preços", "ocre", "precos"],
  ["contas", "Contas nacionais e regionais", "ardosia", "contas"],
  ["meio_ambiente", "Meio ambiente", "verde", "ambiente"],
  ["gestao", "Gestão pública municipal", "petroleo", "gestao"],
];

/** Macrotemas por id, sem depender do rótulo. Os assuntos entram abaixo, com a família do macrotema. */
export const THEME_BY_ID: Record<string, ThemeVisual> = Object.fromEntries(
  MACROTEMAS.map(([id, , family, icon]) => [id, { family, icon }]),
);

/** Macrotemas pelo rótulo sem acentos nem maiúsculas, para catálogos sem theme_id. */
const THEME_BY_LABEL: Record<string, ThemeVisual> = Object.fromEntries(
  MACROTEMAS.map(([, label, family, icon]) => [normalize(label), { family, icon }]),
);

/**
 * Assuntos (temas do SIDRA e de outras fontes) agrupados pelo macrotema (configs/catalog/assunto-macrotema.toml).
 * A cor vem da família do macrotema; o ícone é próprio do assunto. Quando o assunto é o próprio
 * macrotema com outro id (ex.: sidra_saude), repete o ícone dele.
 */
const ASSUNTOS: Record<string, Record<string, ThemeIconName>> = {
  agro: {
    abate_de_animais: "drumstickBite", agricultura_familiar: "peopleRoof", agroindustria_rural: "jar",
    agropecuaria: "agro", caracteristicas_dos_estabelecimentos_agropecuarios: "organizacaoAgraria",
    caracteristicas_dos_produtores_agropecuarios: "hatCowboy", confederacao_da_agricultura_e_pecuaria_do_brasil_cna: "buildingWheat",
    geral_contribuicao_dos_polinizadores_para_as_producoes_a: "bug", couro: "vest", extracao_vegetal: "leaf",
    floricultura: "spa", horticultura: "carrot", lavouras_temporarias: "agro", leite: "bottleDroplet",
    movimentacao_financeira: "transferencia", ovos_de_galinha: "egg", pecuaria: "cow", pessoal_ocupado: "peopleCarryBox",
    producao_de_pescado_maritima_e_continental: "fish", producao_vegetal: "seedling", silvicultura: "ambiente",
    terras_em_uso_agrossilvipastoril: "mountainSun", uso_de_agrotoxicos: "sprayCan", uso_de_fertilizantes: "flaskVial",
    valores_monetarios_na_agropecuaria: "sackDollar",
  },
  comercio: { balanca_comercial: "ship", sidra_comercio: "comercio" },
  construcao: { construcao_civil: "construcao" },
  consumo: {
    aquisicao: "basketShopping", comportamento_alimentar: "burger", consumo_alimentar: "utensils",
    consumo_familias: "consumo", despesa: "receipt", fome_zero_e_agricultura_sustentavel: "bowlRice",
    seguranca_alimentar: "bowlFood",
  },
  contas: {
    consumo_de_energia_per_capita: "energia", geral_contas_nacionais_anuais: "contas", contas_nacionais_e_regionais: "contas",
    contas_nacionais: "contas", energia_limpa_e_acessivel: "solarPanel", grau_de_endividamento: "creditCard",
    intensidade_energetica: "gaugeHigh", parcerias_e_meios_de_implementacao: "handshakeAngle",
    participacao_de_fontes_renovaveis_na_oferta_de_energia: "wind", produto_interno_bruto_per_capita: "coins",
    taxa_de_investimento: "moneyBillTrendUp",
  },
  domicilios: {
    adequacao_de_moradia: "houseCircleCheck", aglomerado_subnormal: "mapLocationDot", caracteristicas_do_domicilio: "houseChimney",
    sidra_domicilios: "casa", faces_de_logradouros: "signsPost", familias: "peopleRoof", responsavel_pelo_domicilio_familia: "houseUser",
  },
  educacao: {
    caracteristicas_da_escola: "school", sidra_educacao: "educacao", educacao_de_qualidade: "bookOpenReader",
    equipamentos_de_ensino: "chalkboardUser", escolaridade: "userGraduate", frequencia_escolar: "schoolCircleCheck",
    instrucao_e_educacao: "book", taxa_de_alfabetizacao: "spellCheck", taxa_de_escolarizacao: "children",
  },
  empresas: {
    sidra_empresas: "empresas", empresas_e_outras_organizacoes: "empresas", entidades_sem_fins_lucrativos: "entidade",
    fundacoes_e_associacoes_sem_fins_lucrativos: "handsHoldingCircle", gastos_com_pesquisa_e_desenvolvimento_p_d: "microscope",
    organizacoes_da_sociedade_civil: "cidadania", geral_pesquisa_de_inovacao: "lightbulb", unidades_locais: "locationDot",
  },
  gestao: {
    agenda_21_local: "listCheck", articulacoes_interinstitucionais: "diagramProject", existencia_de_conselhos_municipais: "comments",
    gestao_municipal: "gestao", informacoes_basicas_municipais: "clipboardList",
    geral_pesquisa_de_informacoes_basicas_municipais: "clipboardList", patrimonio_cultural: "monument",
  },
  industria: { sidra_industria: "industria", industria_inovacao_e_infraestrutura: "gears" },
  meio_ambiente: {
    biodiversidade: "dove", cidades_e_comunidades_sustentaveis: "treeCity", comites_de_bacias_hidrograficas: "water",
    geral_contas_de_especies_ameacadas: "frog", desenvolvimento_sustentavel: "recycle", desertificacao_e_arenizacao: "sunPlantWilt",
    desmatamento_do_cerrado: "plantWilt", desmatamento_nos_biomas: "plantWilt",
    emissoes_de_origem_antropica_dos_gases_associados_ao_ef_182d46c5: "smog", especies_extintas_e_ameacadas_de_extincao: "frog",
    especies_invasoras: "spider", gasto_publico_com_protecao_ao_meio_ambiente: "recebimento", sidra_meio_ambiente: "ambiente",
    geral_objetivos_de_desenvolvimento_sustentavel: "bullseye", queimadas_e_incendios_florestais: "fire",
    rejeitos_radioativos_geracao_e_armazenamento: "radiation", trafico_criacao_e_comercio_de_animais_silvestres: "crow",
    vida_na_agua: "fishFins", vida_terrestre: "paw", vida_util_das_reservas_minerais: "gem",
    geral_areas_urbanizadas_do_brasil: "urbanismo", areas_protegidas: "shieldHeart",
  },
  populacao: {
    caracteristicas_da_pessoa: "idCard", caracteristicas_gerais_da_populacao: "pessoas",
    caracteristicas_gerais_dos_indigenas: "cidadania", geral_censo_demografico: "clipboardUser", cor_ou_raca: "usersBetweenLines",
    deslocamento: "route", emigracao: "planeDeparture", esperanca_de_vida_ao_nascer: "hourglassHalf", etnia: "cidadania",
    fecundidade: "personPregnant", lingua_falada: "comments", migracao: "personWalkingLuggage",
    migracao_e_deslocamento: "personWalkingArrowRight", mortalidade: "deceased", nupcialidade: "ring",
    nupcialidade_e_fecundidade: "ring", pessoas: "pessoas", populacao_e_terras_indigenas: "mapLocation",
    populacao_indigena: "cidadania", populacao_quilombola: "cidadania", populacao_residente_em_areas_costeiras: "umbrellaBeach",
    geral_projecao_da_populacao: "arrowUpRightDots", razao_de_dependencia: "previdencia",
    registro_de_nascimento: "stamp", religiao: "placeOfWorship", taxa_de_crescimento_da_populacao: "arrowTrendUp",
    taxa_de_fecundidade: "personPregnant", taxa_de_mortalidade_infantil: "deceased", terras_indigenas: "mapLocation",
    territorio: "map", territorios_quilombolas: "mapLocation",
  },
  precos: { indice_de_precos_ao_produtor: "tags", indices_de_precos: "precos" },
  registro_civil: {
    sidra_registro_civil: "registro", casamentos: "ring", divorcios: "peopleArrows", nascidos_vivos: "baby",
    separacoes: "peopleArrows", obitos: "deceased",
  },
  saneamento: {
    abastecimento_de_agua: "gota", coleta_seletiva_de_lixo: "recycle", destinacao_final_do_lixo: "dumpster",
    doencas_relacionadas_ao_saneamento_ambiental_inadequado: "bacteria", esgotamento_sanitario: "toilet",
    gestao_municipal_de_saneamento_basico: "gestao", limpeza_urbana_e_coleta_de_lixo: "broom",
    manejo_de_residuos_solidos: "trashCan", manejo_de_aguas_pluviais: "cloudShowersHeavy", tratamento_de_esgoto: "filter",
    agua_potavel_e_saneamento: "droplet",
  },
  saude: {
    acidentes: "carBurst", alimentacao: "appleWhole", antropometria: "weightScale", aquisicao_de_produtos_alimenticios: "basketShopping",
    asma: "lungs", atencao_primaria_a_saude: "houseMedical", atividade_fisica: "personRunning", boa_saude_e_bem_estar: "saude",
    caracteristicas_basicas: "idCard", caracteristicas_do_domicilio_e_servicos_domiciliares_de_saude: "houseChimneyMedical",
    caracteristicas_do_trabalho_e_apoio_social: "handHoldingHand", cobertura_de_plano_de_saude: "fileMedical",
    coeficiente_de_mortalidade_por_homicidios_ou_por_aciden_04021822: "deceased", contexto_familiar: "peopleRoof",
    contexto_socioeconomico: "scaleUnbalanced", covid_19: "virusCovid", criancas_com_menos_de_2_anos: "babyCarriage",
    deficiencia: "universalAccess", doencas_cronicas: "notesMedical", doencas_transmissiveis: "virus",
    escolaridade_materna_e_paterna: "bookOpen", higiene_e_saude_bucal: "tooth", idosos: "previdencia",
    imagem_corporal: "personHalfDress", imagem_corporal_atitude_em_relacao_ao_peso_corporal_e_e_f4a3b067: "personHalfDress",
    incidencia_de_aids: "ribbon", informacoes_gerais: "circleInfo", oferta_de_servicos_basicos_de_saude: "hospital",
    paternidade_e_pre_natal_do_parceiro: "assistencia", percepcao_do_estado_de_saude: "faceSmile",
    prevalencia_de_desnutricao_total: "plateWheat", pre_natal: "personPregnant", sidra_saude: "saude", saude_da_mulher: "venus",
    saude_mental: "brain", saude_sexual_e_reprodutiva: "venusMars", situacoes_em_casa_e_na_escola: "schoolFlag",
    tabaco_na_escola: "banSmoking", tabagismo: "smoking", uso_de_cigarro: "smoking", uso_de_drogas: "pills",
    uso_de_servico_de_saude: "stethoscope", uso_de_alcool: "wineBottle", vida_sexual: "heart", violencia: "personHarassing",
  },
  seguranca: {
    acidentes_violencia_e_seguranca: "seguranca", furto_e_roubo: "peopleRobbery", paz_justica_e_instituicoes_eficazes: "judiciaria",
    sidra_seguranca: "seguranca", sensacao_de_seguranca: "userShield",
  },
  servicos: {
    alojamento_e_ou_alimentacao: "bed", atividades_imobiliarias: "key", correio_e_ou_telecomunicacoes: "envelope",
    empresarial_nao_financeiro: "pessoaCnpj", hospedagem: "hotel", informatica: "laptop", outras_atividades_de_servicos: "servicos",
    publicidade: "bullhorn", receitas: "cashRegister", sidra_servicos: "servicos", servicos_audiovisuais: "film",
    servicos_empresariais_nao_financeiros: "pessoaCnpj", servicos_prestados_as_empresas: "buildingUser",
    servicos_prestados_as_familias: "bellConcierge", tecnologia_da_informacao: "laptopCode", transportes: "truck",
    turismo: "suitcaseRolling",
  },
  tecnologia: {
    acesso_a_servicos_de_telefonia: "phone", acesso_a_internet: "wifi", internet: "wifi",
    tecnologia_de_informacao_e_comunicacao: "tecnologia",
  },
  trabalho: {
    atividade: "trabalho", caracteristicas_adicionais_do_mercado_de_trabalho: "userClock", erradicacao_da_pobreza: "recebimento",
    igualdade_de_genero: "venusMars", igualdade_etnico_racial: "usersBetweenLines", mercado_de_trabalho: "trabalho",
    mulheres_em_trabalhos_formais: "personDress", outras_formas_de_trabalho: "peopleCarryBox", populacao_desocupada: "userXmark",
    programas_sociais_do_governo: "assistencia", reducao_das_desigualdades: "scaleUnbalanced", rendimento: "moneyBillWave",
    rendimento_de_todas_as_fontes: "moneyBillWave", rendimento_domiciliar_per_capita: "moneyBillWave",
    rendimento_familiar_per_capita: "moneyBillWave", rendimento_medio_mensal: "moneyBillWave", teletrabalho: "houseLaptop",
    trabalho_de_criancas_e_adolescentes: "child", trabalho_decente_e_crescimento_economico: "trabalho",
    trabalho_rendimento: "trabalho", trabalho_e_rendimento: "trabalho", trabalho_infantil: "child",
    trabalho_por_meio_de_plataformas_digitais: "mobileScreenButton", indice_de_gini_da_distribuicao_do_rendimento: "scaleUnbalancedFlip",
  },
};

for (const [macro, assuntos] of Object.entries(ASSUNTOS)) {
  const family = THEME_BY_ID[macro]?.family ?? "cinza";
  for (const [id, icon] of Object.entries(assuntos)) THEME_BY_ID[id] ??= { family, icon };
}

/** Tema desconhecido: família neutra própria, para não se passar por Segurança ou Indústria. */
const FALLBACK: ThemeVisual = { family: "cinza", icon: "generico" };

export function normalize(text: string): string {
  return text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase().trim();
}

export function themeVisual(theme: { theme_id?: string; label: string }): ThemeVisual {
  return (theme.theme_id && THEME_BY_ID[theme.theme_id]) || THEME_BY_LABEL[normalize(theme.label)] || FALLBACK;
}

/** Variáveis CSS da família, para usar em style={...} no contêiner do tema. */
export function themeStyle(family: ThemeFamily): CSSProperties {
  return {
    "--theme-band": `var(--odbr-theme-${family}-band)`,
    "--theme-icon-bg": `var(--odbr-theme-${family}-icon-bg)`,
    "--theme-icon": `var(--odbr-theme-${family}-icon)`,
    "--theme-border": `var(--odbr-theme-${family}-border)`,
  } as CSSProperties;
}
