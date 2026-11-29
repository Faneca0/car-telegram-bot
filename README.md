# CarBot V7

Bot privado de investigação automóvel. Introduz uma matrícula portuguesa ou VIN no Telegram. O dossiê indica que fontes responderam, as datas disponíveis e o grau de confirmação dos registos. Usa `/pdf` depois de gerar o dossiê para exportar a informação independente. Dados MyCarPlate ficam fora da exportação. O PDF apresenta gráficos próprios para leituras datadas de quilometragem. Os preços anunciados e declarados com datas distintas podem aparecer em gráficos separados quando não há valores incompatíveis na mesma data.

## Pesquisa local e internacional

- O destino existente para pesquisa internacional é Tavily, com o modo gratuito e a reserva de créditos configurados no servidor. `CARBOT_VIN_EXTRA_SEARCHES=0` preserva a única consulta internacional geral por VIN. Para permitir pesquisas regionais adicionais, define um valor entre 1 e 3. As pesquisas adicionais usam apenas VIN independente e param quando há evidência suficiente, falha de fonte ou limite de créditos.
- `CARBOT_RESEARCH_OLLAMA=1` permite que o modelo local ordene os países elegíveis. O modelo recebe códigos de países, sem dados do veículo, e só pode reordenar a lista proposta. O cálculo de risco e a extração de factos usam regras determinísticas.
- `/custo eletrico 15000 | 18 | 0,24 | 0 | 250` estima o custo com os valores indicados pelo utilizador, em km/ano, kWh/100 km, €/kWh, IUC/ano e manutenção/ano.
- Documentos são opcionais. O PDF é lido localmente e o bot pede confirmação antes de associar campos, quilometragens ou uma medição de bateria. Para SoH, inclui o VIN, a data explícita do teste e o valor percentual explicitamente identificado como medido. Com identidade coincidente, também lê a data explícita da matrícula portuguesa e o país de proveniência quando o rótulo e o país são reconhecidos. A primeira matrícula e o país de fabrico continuam a ser dados distintos. O bot não autentica o documento. `/apagarregistos CONFIRMAR` elimina os registos pessoais e os novos dados técnicos documentais do veículo selecionado.

Com consumo elétrico homologado num documento associado, o dossiê apresenta um cenário automático de energia para 15 000 km elétricos por ano. Configura `CARBOT_ELECTRIC_TARIFF_EUR_KWH` no servidor para incluir os euros. O cenário exclui perdas de carregamento e taxas fixas.

O orçamento de importação aparece automaticamente quando um documento associado indica proveniência estrangeira ou custos orçamentados, sem haver data de matrícula portuguesa associada. Usa o preço pedido já declarado ou um preço recente de anúncio estrangeiro associado por VIN independente, e montantes explicitamente identificados como estimativas. Um imposto por apurar deixa o orçamento em subtotal.

## Atualização no Ubuntu

Requer um checkout limpo do GitHub e uma unidade systemd ativa, com `WorkingDirectory` apontado para o checkout e `ExecStart` a executar diretamente o Python do venv indicado. Os caminhos abaixo são exemplos. Em instalações diferentes, confirma a unidade, o diretório e `CAR_DB_PATH` antes da atualização. O script aceita caminhos de venv e SQLite relativos ao checkout. Usa o Python do venv atual, desde que seja 3.10 ou mais recente e tenha suporte para criar venvs. Se necessário, define `CARBOT_PYTHON=/caminho/para/python3.12` na última linha, antes de `bash`. Para uma unidade de sistema, usa `CARBOT_SYSTEMD_SCOPE=system bash -s --` na última linha.

```sh
git -C "$HOME/car-telegram-bot" fetch origin codex/carbot-v7 &&
git -C "$HOME/car-telegram-bot" show FETCH_HEAD:deploy/update-ubuntu.sh |
  bash -s -- "$HOME/car-telegram-bot" carbot.service codex/carbot-v7 .venv car_reports.db
```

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
