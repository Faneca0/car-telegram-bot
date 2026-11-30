# Catálogos mecânicos CarBot

`ademe_2026-11-15.csv` é um extrato técnico deduplicado do Car Labelling da ADEME, edição de 15/11/2026. As colunas retidas descrevem o mercado francês, a versão comercial, a energia, a cilindrada, a potência e a caixa. A edição não identifica VIN, código do motor ou tipo/variante/versão do CoC. A redistribuição do extrato está coberta pela Licence Ouverte / Open Licence 2.0. A fonte original tem MD5 `6f7902273fec24728f2c58d3d69a5394`. [ADEME Car Labelling](https://www.data.gouv.fr/datasets/ademe-car-labelling) · [Licence Ouverte 2.0](https://www.etalab.gouv.fr/wp-content/uploads/2017/04/ETALAB-Licence-Ouverte-v2.0.pdf)

`mechanical.json` reúne factos técnicos resumidos, por fonte, com âmbito de aplicação. Os valores próprios de fabricantes, ofertas e manuais têm de ser confirmados na fonte para o veículo concreto. `mechanical.sqlite3` é o índice de distribuição. Para o regenerar e medir a cobertura, corre `python mechanical_catalogue.py --build`. A base de dados pessoal mantém os documentos e orçamentos de cada utilizador.

## Proveniência e reutilização

- Os comunicados de fabricantes, manuais e publicações de inspeção são resumidos por factos e mantêm ligações para os originais. As bases e os manuais completos não são redistribuídos.
- As referências agregadas de ADAC e TÜV descrevem os grupos e períodos concretos. O bot não calcula probabilidades individuais. [ADAC Pannenstatistik](https://www.adac.de/rund-ums-fahrzeug/unfall-schaden-panne/adac-pannenstatistik-2026/) · [TÜV Report 2026](https://www.tuev-verband.de/pressemitteilungen/tuev-report-2026)
- O portal IDAE disponibiliza o histórico para consulta. As condições IDAE limitam a reprodução e distribuição pública dos conteúdos. Usa CARBOT_IDAE_CATALOGUE com autorização compatível. O enriquecimento por código usa a mesma chave estrita de homologação e tipo/variante/versão da V8.1. [Guia IDAE e CSV](https://coches.idae.es/guia-emisiones-consumos) · [Aviso legal IDAE](https://www.idae.es/aviso-legal)
- As recolhas têm âmbitos próprios. A campanha NHTSA incluída é apresentada para origem americana documentada. Safety Gate e KBA ficam como portais de confirmação. DEKRA é usado no fluxo de associação documental. [Safety Gate](https://ec.europa.eu/safety-gate-alerts/screen/webReport) · [KBA](https://www.kba.de/) · [DEKRA](https://www.dekra.de/)
- As referências portuguesas de custo são valores horários médios referidos pela ANECRA em entrevista ao ACP. O tempo de trabalho, os preços de peças e o regime de IVA dependem do orçamento. [ACP](https://www.acp.pt/o-clube/revista-acp/podcasts/detalhe/falta-de-mao-de-obra-pressiona-custos-nas-oficinas)

## Arquivo histórico ADEME

A edição oficial de março de 2015 integra o pacote V9. O importador local
`mechanical_catalogue.py --build` verifica o SHA-256 do ZIP oficial e importa
o CNIT, o tipo/variante/versão, a designação comercial, a energia, a potência
e a descrição da transmissão. O índice mantém este arquivo separado das
variantes recentes e das regras de manutenção. A edição tem 20 880 referências
e 20 823 pares CNIT e tipo/variante/versão distintos. Esses números contam
referências francesas e podem incluir configurações comerciais repetidas.
O dossiê consulta este arquivo por marca, modelo e código documental exatos.
Os resultados são candidatos históricos, sem confirmação individual ou uso
em impostos. A origem está marcada como Licence Ouverte no catálogo público.
[Arquivo oficial ADEME](https://www.data.gouv.fr/datasets/emissions-de-co2-et-de-polluants-des-vehicules-commercialises-en-france)
