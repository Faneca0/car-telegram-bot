# CarBot V10

Bot privado de investigação automóvel. Introduz uma matrícula portuguesa ou VIN no Telegram. O dossiê indica que fontes responderam, as datas disponíveis e o grau de confirmação dos registos. O PDF segue automaticamente depois das imagens do painel. O comando `/pdf` repete o envio. Dados MyCarPlate ficam fora da exportação. O PDF apresenta gráficos próprios para leituras datadas de quilometragem. Os preços anunciados e declarados com datas distintas podem aparecer em gráficos separados quando não há valores incompatíveis na mesma data.

[Operação, instalação, recuperação e validação da V10](V10.md)

## Pesquisa local e internacional

- O destino existente para pesquisa internacional é Tavily, com o modo gratuito e a reserva de créditos configurados no servidor. `CARBOT_VIN_EXTRA_SEARCHES=0` preserva a única consulta internacional geral por VIN. Para permitir pesquisas regionais adicionais, define um valor entre 1 e 3. As pesquisas adicionais usam apenas VIN independente e param quando há evidência suficiente, falha de fonte ou limite de créditos.
- `CARBOT_RESEARCH_OLLAMA=1` permite que o modelo local ordene os países elegíveis. O modelo recebe códigos de países, sem dados do veículo, e só pode reordenar a lista proposta. O cálculo de risco e a extração de factos usam regras determinísticas.
- `/custo eletrico 15000 | 18 | 0,24 | 0 | 250` estima o custo com os valores indicados pelo utilizador, em km/ano, kWh/100 km, €/kWh, IUC/ano e manutenção/ano.
- Documentos são opcionais. O PDF é lido localmente e o bot pede confirmação antes de associar campos, quilometragens ou uma medição de bateria. Para SoH, inclui o VIN, a data explícita do teste e o valor percentual explicitamente identificado como medido. Com identidade coincidente, também lê a data explícita da matrícula portuguesa e o país de proveniência quando o rótulo e o país são reconhecidos. A primeira matrícula e o país de fabrico continuam a ser dados distintos. O bot não autentica o documento. `/apagarregistos CONFIRMAR` elimina os registos pessoais e os novos dados técnicos documentais do veículo selecionado.

## Fiscalidade e inteligência financeira

O painel e o PDF apresentam IUC, ISV, orçamento de importação, energia e projeções a 1, 3 e 5 anos. Depois de gerar o dossiê, podes consultar as estimativas com `/iuc`, `/isv` e `/importacao` na mesma sessão autenticada.

O motor cobre o regime geral dos ligeiros de passageiros M1, com tabelas por exercício de 2025 e 2026. Usa o [Código do IUC](https://info.portaldasfinancas.gov.pt/pt/informacao_fiscal/codigos_tributarios/Cod_download/Documents/IUC.pdf), o [guia de taxas de 2025 da AT](https://info.portaldasfinancas.gov.pt/pt/apoio_contribuinte/Folhetos_informativos/Documents/SFP-Taxas-2025.pdf), o [Código do ISV](https://info-aduaneiro.portaldasfinancas.gov.pt/pt/legislacao_aduaneira/codigos_aduaneiros/Documents/CISV.pdf) e o [Ofício Circulado 25099/2026](https://info-aduaneiro.portaldasfinancas.gov.pt/pt/legislacao_aduaneira/oficios_circulados_doclib/Documents/Oficio-Circulado-25099-2026.pdf). Anos sem tabela verificada ficam por apurar. O orçamento usa estimativas do regime geral e mantém o IVA adicional e outros encargos como valores declarados. O ISV para veículos usados segue a liquidação provisória pela Tabela D. A avaliação individual e as demais isenções dependem da AT.

Nos PDFs associados ao VIN ou matrícula, usa rótulos explícitos para os dados técnicos e para os valores do cenário. Inclui os seguintes campos, conforme aplicável.

- IUC — categoria de homologação M1, primeira matrícula e respetivo país, cilindrada, combustível do motor térmico e CO₂ homologado com o ciclo fiscal NEDC ou WLTP. O cálculo usa a matrícula em PT/UE/EEE para as categorias A e B. A categoria A dispensa CO₂.
- ISV — país de proveniência UE, condição para ISV (`novo` sem matrícula definitiva ou `usado` com matrícula definitiva comunitária), data de introdução no consumo e, para usados, termo do prazo da DAV. Acrescenta o tipo de propulsão (`combustão`, `híbrido` ou `híbrido plug-in`), autonomia em modo elétrico, norma Euro e, a gasóleo, partículas em g/km ou `sem comprovativo`. O dossiê indica a data de hoje como data do cenário quando não há uma data de introdução no consumo declarada.
- Orçamento — preço pedido declarado ou anúncio estrangeiro recente associado, transporte orçamentado, legalização orçamentada e IVA adicional e direitos estimados. Indica zero onde houver confirmação de inexistência de encargos. A comparação usa a mediana dos anúncios portugueses elegíveis do catálogo de mercado.
- Energia — consumo de combustível homologado em L/100 km, consumo elétrico homologado em kWh/100 km, preço do combustível em €/L e tarifa de carregamento em €/kWh. O cenário usa 15 000 km/ano na ausência de quilometragem anual declarada. O preço DGEG só é consultado com a opção de custos e o acesso externo ativos. Para plug-in, indica o ciclo dos consumos ponderados para somar os custos dos dois vetores quando ambos provêm do mesmo ensaio.
- Projeções — aquisição, energia, IUC e outras despesas anuais declaradas. A revenda estimada para cada horizonte permite calcular o custo líquido. Os horizontes usam preços e IUC constantes, com subtotais sempre que faltam componentes.

### Catálogos técnicos

`CARBOT_ADEME_CATALOGUE` e `CARBOT_IDAE_CATALOGUE` são caminhos opcionais para ficheiros JSON locais preparados a partir dos dados cuja reutilização esteja autorizada. O pacote inclui o leitor. As origens dos dados são [ADEME Car Labelling](https://www.data.gouv.fr/datasets/ademe-car-labelling) e [base de dados IDAE](https://coches.idae.es/base-datos).

O ficheiro tem `schema_version: 1`, `source` (`ADEME` ou `IDAE`), `published_on` (AAAA-MM-DD), `license` e `vehicles`. Cada linha contém `make`, `model`, `approval` (homologação), `variant_version` (tipo/variante/versão), `cycle` (`NEDC` ou `WLTP`) e pelo menos um consumo medido no ensaio, `fuel_consumption` em L/100 km ou `consumption` em kWh/100 km. Inclui apenas linhas com correspondência de homologação verificável. Se os dois catálogos divergirem, o consumo fica por apurar. Os consumos documentais têm prioridade. O leitor não envia identificadores nem usa especificações do catálogo para calcular impostos.

Os testes fiscais comparam resultados com cálculos independentes a partir dos escalões e regras publicados pela AT. Um caso de teste reutiliza os dados técnicos do exemplo de um diesel usado da UE, publicado no [manual de procedimentos da AT](https://info-aduaneiro.portaldasfinancas.gov.pt/pt/destaques/manuais/Documents/Manual_Procedimentos_Simplificado_ISV.pdf), com as tabelas de 2026. O [simulador oficial](https://info.portaldasfinancas.gov.pt/pt/apoio_ao_contribuinte/Cidadaos/Veiculos/Compra/Paginas/default.aspx) exige autenticação para obter simulações atuais.

## Mecânica, manutenção e fiabilidade

Ao analisar uma matrícula ou VIN, o bot cruza os documentos associados e os dados independentes com o índice SQLite em catalogues/mechanical.sqlite3. Uma variante possível exige confirmação pelo CoC ou fabricante. Contradições documentais suspendem a correspondência. Na ausência de histórico, o dossiê pede comprovativos e indica os limiares já atingidos. O SoH medido continua a exigir um relatório com VIN e data.

Os PDFs de oficina podem incluir os campos técnicos habituais e rótulos explícitos para código de motor, geração, versão comercial, código e tipo de caixa e data de produção. Para registar um serviço, uma avaria ou um orçamento com os valores legíveis no documento, o fluxo de associação aceita estas linhas junto ao VIN ou matrícula.

    Manutenção efetuada: oleo_motor | AAAA-MM-DD | QUILOMETRAGEM
    Avaria documentada: dpf | AAAA-MM-DD
    Orçamento oficina: distribuicao | AAAA-MM-DD | MONTANTE
    Orçamento oficina: travoes | AAAA-MM-DD | MINIMO | MAXIMO

As operações suportadas estão em buyer_checks.OPERATIONS. O bot pede confirmação antes de guardar. Um único orçamento recente pode aparecer como custo adicional na projeção V8.1. Quando há vários, a projeção pede a confirmação de sobreposições. As referências públicas de mão de obra são médias separadas por tipo de oficina. Custos concretos exigem um orçamento aplicável.

A base inclui variantes técnicas das 20 marcas prioritárias. Os planos incluídos abrangem edições documentadas de Toyota Yaris, Mazda CX-5, Mazda3 BP (SKYACTIV-G 122, X 180 e D 116), Hyundai Kona, Tesla, Kia EV6 (2026), Kia e-Niro (2022), Kia Sportage (2024, 1.6 a gasolina e diesel) e Škoda Enyaq. Os planos Kia exigem o ano-modelo identificado. No Sportage é também necessária a cilindrada e o tipo de combustível. O programa principal presume utilização normal e aponta os intervalos alternativos do óleo quando se aplicar o plano de utilização severa. Quando a identificação vem de um anúncio público associado, o plano é condicional. O catálogo foi validado com 12 configurações de referência, incluindo dados ambíguos e incompatíveis. Para calcular a cobertura do índice, executa python mechanical_catalogue.py.

O painel abre ligações para as primeiras fontes selecionadas. O PDF inclui as restantes referências aplicáveis. Nas sessões com dados protegidos, o PDF utiliza a evidência mecânica independente. CARBOT_MECHANICAL_OLLAMA=1 permite ao Ollama local ordenar os pontos já fundamentados, respeitando a opção de IA da sessão. Só são aceites índices que preservam todos os pontos. O texto factual em português provém do catálogo revisto e das regras do bot.

### Cobertura das fontes

| Fonte | Uso |
| --- | --- |
| ADEME | Extrato técnico francês incluído com licença aberta. A edição não contém códigos de motor ou TVV do CoC. |
| IDAE | Leitor local por homologação e tipo/variante/versão. A redistribuição exige autorização. |
| Fabricantes | Famílias, planos, campanhas e coberturas com fonte e âmbito. |
| ADAC | Observações selecionadas da estatística alemã de assistências. |
| TÜV | Coortes selecionadas do comunicado público. A base comercial completa exige acesso próprio. |
| RappelConso | Mantém o catálogo francês existente e inclui uma referência técnica direta à recolha Kia EV6. |
| NHTSA | Mantém o descodificador. Inclui uma campanha Ford limitada a exemplares de origem americana. |
| DEKRA | Mantém a leitura de relatórios de inspeção apresentados e associados pelo utilizador. |
| Safety Gate e KBA | Portais de confirmação pública. |

A proveniência e atribuição constam da [documentação dos catálogos](catalogues/README.md).

## Atualização no Ubuntu

Requer um checkout limpo do GitHub e uma unidade systemd ativa, com `WorkingDirectory` apontado para o checkout e `ExecStart` a executar diretamente o Python do venv indicado. Os caminhos abaixo são exemplos. Em instalações diferentes, confirma a unidade, o diretório e `CAR_DB_PATH` antes da atualização. O script aceita caminhos de venv e SQLite relativos ao checkout. Usa o Python do venv atual, desde que seja 3.10 ou mais recente e tenha suporte para criar venvs. Se necessário, define `CARBOT_PYTHON=/caminho/para/python3.12` na última linha, antes de `bash`. Para uma unidade de sistema, usa `CARBOT_SYSTEMD_SCOPE=system bash -s --` na última linha.

O pacote V8.2 contém o bundle Git completo e o instalador local. Extrai o ZIP e, nessa pasta, executa o seguinte comando com os caminhos da tua instalação. A revisão instalada deve ser antecessora da revisão do pacote.

    bash install-bundle.sh carbot-v8.2.bundle "$HOME/car-telegram-bot" carbot.service .venv car_reports.db

O script instala os pré-requisitos de sistema se faltarem, valida a revisão e as dependências num diretório separado e mantém o serviço anterior ativo até essa validação terminar. Guarda uma cópia privada da configuração e da base SQLite. Atualiza o catálogo público RappelConso, quando já existe na localização padrão junto à base de dados. Define `CARBOT_REFRESH_CATALOGUE=0` se o servidor estiver configurado para trabalhar sem atualizações externas do catálogo. Depois inicia o serviço com a nova versão e verifica o estado do systemd. Se esta fase falhar, restaura o código, o venv, a base e o catálogo. As cópias ficam em `${XDG_STATE_HOME:-$HOME/.local/state}/carbot/backups`. A verificação local do serviço não é um teste de ponta a ponta ao Telegram.

## Validação com veículos autorizados

```sh
python validar_20.py V62_privado.csv --modelo
python validar_20.py V7_privado.csv --modelo
# Preenche os dois CSV antes da comparação.
python validar_20.py V7_privado.csv --anterior V62_privado.csv
```

Usa CSVs privados separados por ponto e vírgula, com os mesmos IDs pseudónimos nas duas versões. Inclui `id`, `grupo`, `testado`, `autorizado`, `eletrico` e os pares `vin_referencia`/`vin_bot`, `marca_referencia`/`marca_bot`, `modelo_referencia`/`modelo_bot`, `cor_referencia`/`cor_bot`, `km_referencia`/`km_bot`. Os grupos existentes são `PT recente`, `PT antigo`, `Importado` e `Histórico conhecido`.

Também aceita `fotos_associadas`, `fotos_apresentadas`, `leituras_km`, `registos_historicos`, `contradicoes`, `tempo_segundos`, `creditos` e colunas `erros_<fonte>`. Usa zero quando a métrica foi observada e estava a zero. Deixa vazio quando não foi medida. Regista tempos e consumo em condições comparáveis, com o mesmo estado de cache e os mesmos serviços ativados. O programa imprime apenas totais e percentagens.

## Limites de cobertura

Anúncios, lotes, resultados do OCR e descodificações de modelo têm níveis diferentes de confirmação. Os preços de anúncio não medem vendas. NHTSA vPIC tem cobertura sobretudo norte-americana. A ausência de histórico público não permite concluir que não houve danos, furtos, alterações de quilometragem ou encargos. Registos de seguradoras, certidões, histórico oficial de vários países e dados de proprietários podem exigir que o vendedor os obtenha ou partilhe através da via autorizada. As campanhas por marca e modelo merecem confirmação do fabricante para o VIN específico.


## O que falta aferir e desenvolver

| Lista V7 | Base atual | Trabalho pendente |
| --- | --- | --- |
| 1 · Investigação | Matrícula/VIN, pesquisa regional opcional, Ollama na ordenação, quotas e reutilização em sessão | Medir os créditos efetivos e duplicações em uso real. Alargar o cruzamento sem enviar VIN de origem protegida. |
| 2 e 8 · Identificação e documentos | vPIC indicativa, OCR, campos explícitos de DUA/CoC e associação por identidade | Testar datas de matrícula e proveniência extraídas dos rótulos explícitos com documentos reais. Equipamento de fábrica e parsers próprios para faturas e OBD. Validar os leitores HistoVec, Car-Pass, TÜV e DEKRA com exemplares reais. |
| 3 e 4 · Histórico e fotos | Cronologia, DVSA, leilões, anúncios, OCR e análise visual opcional | Medir cobertura em PT e importados. Verificar acesso e licenças para arquivos adicionais. Tratar os danos visuais como suspeitas. |
| 5 · Campanhas e mecânica | Candidatas RappelConso/NHTSA e catálogo limitado de famílias de motores | Integrar apenas fontes com acesso confirmado. Ampliar o catálogo com documentação de fabricante, códigos de motor e intervalos de manutenção. |
| 6 e 7 · Mercado, impostos e elétricos | Comparáveis nacionais, cenário IUC de 2026, custo de carregamento e SoH documental | Mercado europeu comparável, cálculo ISV com tabelas oficiais e casos de referência, custo de importação e cobertura de especificações elétricas por variante. A secção documental lê capacidade bruta/utilizável, AC/DC, autonomia WLTP e consumo quando explicitados. |
| 9 a 11 · Memória, decisão e relatório | SQLite, observações, exportação independente, cronologia e avisos | Medir a precisão da associação, melhorar a avaliação de preço e os gráficos do PDF, e distinguir por fonte o acesso limitado da ausência de registos. |
| 12 a 14 · Regras, entrega e validação | Instalador com cópia e reposição, testes e comparação emparelhada | Recolher 20 casos autorizados e resultados da versão anterior. Validar fontes, latência, créditos e erros reais. |

Históricos de seguradoras, encargos, proprietários e serviços oficiais com acesso restrito precisam de uma via autorizada. O projeto não tem cobertura gratuita confirmada para estes registos.

Para associar HistoVec ou Car-Pass, seleciona o VIN no Telegram e envia o PDF. O leitor experimental exige um VIN explícito e um cabeçalho de quilometragem com datas e leituras em km na mesma linha. Confirma o resumo antes de guardar.

Relatórios de inspeção TÜV e DEKRA também podem fornecer leituras candidatas quando a data da inspeção e o odómetro aparecem com rótulos explícitos na mesma página. O VIN tem de coincidir com o veículo selecionado. Um resultado explícito de aprovação ou reprovação acompanha a leitura candidata e pode aparecer no Telegram e PDF após confirmação. Contagens de deficiências ligeiras, graves ou perigosas são apresentadas quando explicitamente indicadas; a ausência de uma contagem fica sem valor.

## Comparáveis europeus e medição de cada consulta

O dossiê cruza leituras documentais associadas à identidade com as quilometragens de anúncios. Apresenta as datas, os valores e as fontes quando há divergências. Anúncios em portais diferentes podem reproduzir a mesma publicação. Uma descida num anúncio posterior pede confirmação com os documentos.

A secção de preços europeus usa um catálogo local opcional indicado por `CARBOT_MARKET_CATALOGUE`. O bot não pesquisa sites adicionais para obter comparáveis. O administrador só deve usar dados cuja reutilização e publicação de estatísticas sejam permitidas e respeitar a atribuição e as condições da licença. Não incluir nomes de vendedores, matrículas, VINs nem credenciais. Este repositório não distribui um catálogo europeu real.

O JSON deve conter `schema_version: 1`, `source` (nome da origem), `license` (identificador SPDX reconhecido), `published_on` (AAAA-MM-DD) e `listings`. Cada anúncio inclui `kind: "asking_price"`, `source_id`, `advert_id`, `country` (PT, FR, DE, BE, ES, NL ou IT), `observed_on` (AAAA-MM-DD), `price_eur`, `make`, `model`, `year`, `km`, `fuel` e, quando disponíveis, `engine_code`, `engine_size` e `version`. Usa `canonical_advert_id` apenas para anúncios espelhados cuja correspondência foi validada. O ficheiro aceita até 20 000 registos e 4 MB. O bot exige pelo menos cinco anúncios comparáveis por país, observados nos últimos 90 dias. A ficha indica se usa o ano da primeira matrícula ou o ano-modelo, e a data da leitura ou declaração usada para a quilometragem.

O PDF inclui uma medição da elaboração e envio do painel, o número de datas com leituras de odómetro, fotografias coincidentes por OCR, reutilização da pesquisa em sessão, falhas de fontes e créditos Tavily explicitamente comunicados na consulta. Usa esta secção como apoio à validação, regista a latência de ponta a ponta separadamente e confirma no original se uma fotografia pertence de facto ao veículo. Operações sem contagem comunicada ficam explícitas.

## Histórico documental português

O painel de uma matrícula portuguesa tem botões para abrir as páginas do IMT, da ASF e dos documentos do veículo. As leituras e os sinistros associados aparecem automaticamente. Envia o DUA para associar a matrícula e o VIN pelo fluxo de confirmação existente. O relatório de inspeções do IMT é pedido pela matrícula no portal oficial. O bot lê tabelas explícitas de data e quilometragem, e aceita datas com o rótulo «Data do sinistro» ou «Data do acidente» em declarações de seguro e peritagens. Seleciona o VIN ou a matrícula que consta no PDF e confirma a associação no Telegram.

A leitura é conservadora e depende do formato do PDF. A cronologia indica a proveniência documental e as datas extraídas. O bot não autentica o emissor nem reutiliza o VIN protegido do MyCarPlate. A ausência de datas extraídas deixa o histórico de sinistros por apurar.

### Consulta por matrícula ou VIN

A consulta do proprietário autenticado usa automaticamente os conectores públicos ativos. A pesquisa portuguesa inclui anúncios individuais de automóveis e motos. Características, leituras e danos explicitamente declarados são associados pela matrícula e apresentados com o âmbito da fonte. Um VIN publicado só segue para as fontes de histórico quando a associação consta de dois portais distintos ou coincide localmente com o VIN do fornecedor. A pesquisa externa recebe apenas o candidato público. O bot agrupa publicações com texto igual ou muito semelhante ou com a mesma ligação de fotografia. A cronologia mantém observações divergentes ou com datas diferentes e liga cada leitura e dano ao anúncio original no Telegram e no PDF.

A recolha por matrícula requer a configuração existente do modo gratuito da Tavily. A identificação por VIN usa as fontes já disponíveis, incluindo o descodificador público NHTSA vPIC. Registos oficiais e privados dependem do acesso concedido pela entidade. Os PDFs fornecidos pelo utilizador continuam opcionais.

### Alterações entre consultas, motos e recolhas

O painel e o PDF mostram novos anúncios identificáveis, mudanças de preço ou odómetro e diferenças nas fotografias públicas recolhidas. A primeira consulta cria a referência. Sem arquivo autorizado, a comparação vale durante a sessão autenticada. Com CARBOT_ARCHIVE_PUBLIC_FACTS ativo, os valores e as impressões digitais das fontes podem sobreviver ao reinício. A comparação guarda impressões digitais das fotografias, sem guardar os ficheiros. As consultas parciais ou indisponíveis conservam a referência anterior. O comando de apagamento dos registos pessoais também elimina a comparação guardada.

Para motos, o bot apresenta versão, cilindrada, potência, ABS e transmissão quando declarados na fonte pública. A descodificação vPIC pode acrescentar o ABS, se indicado. As campanhas continuam a depender da cobertura dos catálogos.

Nas recolhas RappelConso, o bot exclui incompatibilidades com datas explícitas de fabrico e com gerações explicitamente identificadas. Uma primeira matrícula anterior ao início do período pode excluir uma campanha. O ano-modelo e as datas de venda não substituem a data de fabrico. A aplicação ao VIN deve ser confirmada pelo fabricante.

### Recolhas europeias, equipamento e elétricos

O catálogo mecânico inclui alertas Safety Gate selecionados para Yamaha, Tesla e Škoda. As referências oficiais no dossiê indicam o período e o âmbito publicado. A confirmação final é feita pelo fabricante através do VIN.

A ficha pode propor variantes técnicas europeias a partir do ADEME e de uma identificação anunciada independente. A vPIC acrescenta indicadores de equipamento quando devolve um estado explícito de série, opcional ou indisponível. O equipamento de fábrica de um VIN europeu exige uma fonte própria do fabricante.

Para Renault Megane E-Tech elétrico e Scenic E-Tech elétrico, o relatório mostra tempos DC publicados pela Renault Portugal quando a capacidade indicada permite selecionar uma referência. O mínimo teórico de 20% a 80% exige capacidade utilizável e potência declaradas. As estimativas não constituem medições de bateria.

A ordenação local por Ollama recebe apenas os países elegíveis, os indícios geográficos e categorias de evidência em falta. Os relatórios de diagnóstico registam o número de correspondências da pesquisa por mercado quando houve uma operação regional.

A validação automatizada usa dados de teste e alguns factos publicados. A cobertura real depende de consultas autorizadas no ambiente de produção. O equipamento de fábrica, histórico oficial do IMT, processos de seguradoras e validação direta com o simulador da AT exigem acessos próprios.
