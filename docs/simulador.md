# Simulador de provedor

Enquanto nenhum fornecedor estiver contratado, o sistema usa o adapter `simulator`
(`app/providers/simulator/`). Ele implementa a mesma interface que um adapter real
(`app/providers/base.py`) e devolve os mesmos tipos do modelo canônico. Assim, a
detecção, os alertas e a API podem ser desenvolvidos e testados sem credenciais.

## Como funciona

Cada cenário separa duas coisas:

- **Trajetória real** (`waypoints`): onde a aeronave está, minuto a minuto (posição, altitude,
  velocidade e rumo interpolados).
- **O que o provedor informa** (`provider_updates`): status, flag de diversão, destino
  informado e pouso, cada um a partir de um minuto.

Separar as duas coisas permite simular o risco crítico do arquivo mestre: um provedor que só
confirma a diversão depois do pouso.

Todos os horários são relativos a uma âncora (`SIMULATOR_ANCHOR`, ou o horário em que o
worker sobe). `SIMULATOR_HEAD_START_MINUTES` recua a âncora para os cenários começarem já em
andamento (modo demo, ver [como rodar localmente](rodar-localmente.md)). O simulador é determinístico: a mesma âncora e o mesmo instante sempre
devolvem os mesmos dados.

## Cenários

| Cenário | Voo | O que acontece | Resultado esperado |
| --- | --- | --- | --- |
| `rota_normal` | VLG9100 MAD → BCN | Voo sem anormalidade | Nenhum evento |
| `espera_e_retoma` | VLG9200 MAD → BCN | 3 voltas de espera perto de Barcelona e pouso no destino | Nenhum evento (espera isolada não é diversão) |
| `desvio_para_alternado` | VLG9300 MAD → BCN | Aproxima de Barcelona e desvia para Girona; provedor sinaliza em t=44, ainda no ar | Diversão para LEGE |
| `retorno_a_origem` | VLG9400 BCN → AGP | Volta para Barcelona após ~20 min | Retorno à origem |
| `troca_de_alternado` | VLG9500 MAD → BCN | Afasta-se de Barcelona rumo a Zaragoza e depois segue para Bilbao | Diversão para LEBB; candidato inferido muda de LEZG para LEBB |
| `confirmacao_tardia` | VLG9600 ALC → BCN | Desvia para Reus; provedor só marca a diversão 20 min após o pouso | Diversão para LERS; alerta fecha em pouso real + 30 min |
| `parada_e_segue` | VLG9700 ALC → BCN | Pousa em Reus, fica 24 min no solo e segue para Barcelona; provedor nunca marca diversão | Confirmada em Reus e descartada ao pousar em Barcelona (Q7) |

Os voos são fictícios da Vueling (código ICAO `VLG`), numa malha em torno de Barcelona, e as
trajetórias foram inventadas (Q23).

O campo `expected` de cada cenário guarda esse resultado e é usado pelos testes do motor de
detecção (`tests/test_detection.py`).

## Interface do provedor

| Método | Uso |
| --- | --- |
| `fetch_snapshots(now)` | Estado atual de todos os voos monitorados (chamado a cada ciclo) |
| `fetch_track(external_id, now)` | Histórico de posições (opcional por provedor) |
| `fetch_flight_plan(external_id, now)` | Rota e alternados, se o provedor oferecer |
| `airports()` | Aeroportos conhecidos, para carga inicial |

Falhas são sinalizadas com `ProviderTimeoutError`, `ProviderRateLimitedError` ou
`ProviderUnavailableError`.

## Adicionar um cenário

1. Crie um `Scenario` em `app/providers/simulator/scenarios.py` usando `at_airport`, `between`
   e `holding`.
2. Inclua-o em `DEFAULT_SCENARIOS`.
3. Preencha `expected` e adicione um teste em `tests/test_simulator.py`.
