# Diagnóstico funcional V10

## Caso autorizado 69-MV-07

Duas pesquisas públicas pelo identificador, com e sem hífen, e termos Renault
Clio e anúncio/leilão não devolveram publicação fiável associada ao veículo.
Uma tabela de contratação estrangeira e listas genéricas de peças foram
descartadas. Não foi obtido VIN independente, leitura, sinistro nem fotografia
para este caso nessa pesquisa. A pesquisa pública de diagnóstico é distinta
do conector Tavily do servidor. Não medimos os seus créditos nem o tempo
de produção. Sem acesso à sessão do servidor, não foi possível recolher
as variáveis do processo, o PDF original, a resposta Tavily ou o histórico de
erros. Não foram efetuadas consultas para outros veículos sem autorização.

## Diferenças verificadas localmente

| Antes | Depois |
| --- | --- |
| vPIC podia desaparecer dos estados quando desligado, sem VIN, sem permissão ou após uma falha | O relatório apresenta um estado explícito por fonte. O estado é partilhado no painel Telegram e no texto PDF. |
| A identidade pública deixava de alimentar mecânica se o descodificador ou o perfil já tivessem algum dado | Campos públicos únicos completam as lacunas quando a marca e o modelo disponíveis são compatíveis. O VIN protegido continua fora das pesquisas externas. |
| ADEME histórico só era consultado por TVV e o índice omitira consumo, CO₂ e massa | O índice preserva os valores do ficheiro oficial. Uma referência histórica pode aparecer como candidata por marca, modelo, potência, combustível e período disponível. Não identifica o veículo individual. |
| Consumo do arquivo indisponível para o cálculo de energia | O arquivo pode alimentar um cenário quando existe TVV documental coincidente, combustível coerente e um único valor de consumo. O valor não passa a especificação individual. |
| ISV e legalização apareciam vazios nas consultas nacionais | Apenas aparecem quando há indícios documentais relevantes. As lacunas de custos são apresentadas juntas e os subtotais possíveis continuam visíveis. |
| O PDF podia perder a ficha vPIC obtida na via base de consulta direta por VIN | A ficha de proveniência vPIC é encaminhada para a exportação independente. O teste extrai e verifica texto do PDF final e exclui dados protegidos. |

Exemplo real de catálogo, não identificação do veículo consultado: o arquivo
ADEME inclui Clio diesel de 66 kW com 3,1 L/100 km e 82 g CO₂/km e com
3,5 L/100 km e 90 g CO₂/km. A divergência impede usar uma variante para
atribuir emissões à matrícula. O IUC continua a exigir categoria e restantes
campos fiscais suficientes; uma matrícula portuguesa não prova o país da
primeira matrícula. A cobertura de família, códigos e planos Clio não foi
expandida nesta revisão.

## Verificação no servidor

No Telegram privado autenticado, `/estado` apresenta presença de credenciais
sem os seus valores, disponibilidade local de Tesseract, catálogos e Ollama.
A consulta apresenta estados de fontes na legenda do primeiro painel, métricas
da pesquisa no PDF e, se disponíveis, os resultados independentes. Para
diagnóstico em produção, conserva o relatório anterior e compara as fontes,
tempos, créditos devolvidos e figuras. A ausência de registos numa fonte
consultada não prova ausência de histórico.

## Diagnóstico das fotografias

Uma exceção do coletor português passa a manter o estado de indisponibilidade.
Antes podia transformar-se num estado «ok» apenas porque a configuração
indicava que o conector estava ativo. A medição do PDF mostra operações PT,
candidatas selecionadas, transferências, verificações, rejeições e falhas
utilizando contagens e categorias fixas. A classificação «sem matrícula
coincidente ou formato aceite» é agregada porque ambas as situações podem
produzir uma resposta vazia do verificador. As mensagens originais e URLs
não são incluídas na medição.

O teste de regressão reproduz o percurso de diagnóstico. A validação com
o relatório real de 69-MV-07 continua bloqueada até observar a resposta
do processo em produção. Não se mediram créditos ou tempo reais nem se
executaram consultas a outros veículos neste ambiente.

## Auditoria da passagem de evidências

A ficha técnica usada na mecânica tem agora registos de campo com origem,
unidade, identidade de sessão, grau de confirmação e permissões explícitas.
O descodificador indicativo e o anúncio associado mantêm origens distintas.
Um anúncio incompatível na marca/modelo não preenche lacunas da descodificação.
O modelo não é usado para autorizar consultas externas. O restante percurso
continua a usar os filtros existentes por fonte, incluindo a via do PDF
independente. A migração integral dos dados históricos, fiscais e de mercado
para o mesmo modelo ainda não foi efetuada.

## Catálogos CSV

O importador local `import_technical_catalogue.py` converte CSV ADEME ou IDAE
para o formato exato usado por `technical_catalogues.py`. Exige o mapeamento
explícito dos cabeçalhos, licença autorizada, data da edição, codificação e
separador. As unidades esperadas são L/100 km e kWh/100 km. Um ciclo de ensaio
deve estar indicado como NEDC ou WLTP para importar consumos. O importador
não deduz códigos de homologação nem preenche campos ausentes. Rejeita
catálogos vazios e conserva a versão anterior em caso de falha.
Corre o importador com `--help` para consultar as opções. Configura o JSON
produzido em `CARBOT_ADEME_CATALOGUE` ou `CARBOT_IDAE_CATALOGUE`.

A pasta `~/carbot_data` do Ubuntu não está acessível neste ambiente. Os CSV
reais do servidor continuam por inspecionar, mapear e importar. O arquivo
ADEME existente no repositório mantém a via de leitura própria. Os ficheiros
locais de teste validam a passagem CSV → JSON → leitor, incluindo acentos,
decimais com vírgula e duplicados.

A V10 está incluída nos gatilhos do GitHub Actions. Nesta ronda não houve
acesso a systemd ou ao Telegram em produção. A matrícula 69-MV-07 não foi
reconsultada nesse processo. Os resultados da pesquisa pública anterior e
os testes locais não servem como substituto dessa consulta.
