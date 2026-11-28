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
worker sobe). O simulador é determinístico: a mesma âncora e o mesmo instante sempre
devolvem os mesmos dados.

## Cenários

| Cenário | Voo | O que acontece | Resultado esperado |
| --- | --- | --- | --- |
| `rota_normal` | SIM100 GRU → SDU | Voo sem anormalidade | Nenhum evento |
| `espera_e_retoma` | SIM200 GRU → SDU | 3 voltas de espera perto do Rio e pouso no destino | Nenhum evento (espera isolada não é diversão) |
| `desvio_para_alternado` | SIM300 CGH → SDU | Aproxima do Rio e desvia para GIG; provedor sinaliza em t=44, ainda no ar | Diversão para SBGL |
| `retorno_a_origem` | SIM400 GRU → POA | Volta para GRU após ~20 min | Retorno à origem |
| `troca_de_alternado` | SIM500 BSB → SDU | Afasta-se do Rio rumo a Viracopos e depois muda para Confins | Diversão para SBCF; candidato inferido muda de SBKP para SBCF |
| `confirmacao_tardia` | SIM600 FLN → GRU | Desvia para VCP; provedor só marca a diversão 20 min após o pouso | Diversão para SBKP; alerta fecha em pouso real + 30 min |
| `parada_e_segue` | SIM700 FLN → GRU | Pousa em VCP, fica 24 min no solo e segue para GRU; provedor nunca marca diversão | Confirmada em VCP e descartada ao pousar em GRU (Q7) |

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
