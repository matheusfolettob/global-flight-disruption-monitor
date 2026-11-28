# Escopos do MVP local

O MVP roda no Mac do Matheus, com um comando para subir e outro para parar. Ele acompanha voos
da Vueling (domésticos e internacionais) a cada 15 minutos e mostra as diversões num painel.
O custo fica em até US$ 20/mês.

Cada pacote abaixo vira um PR pequeno, e cada PR abre com um fluxograma (Q28). O MVP está
pronto quando os cenários simulados estiverem corretos, e quando uma semana com dados reais
tiver detectado pelo menos uma diversão real, conferida à mão no FlightAware ou no
Flightradar24 (Q24, Q25).

## Visão geral

```mermaid
flowchart LR
    P1[1 · Ciclo de alertas] --> P2[2 · Simulador Vueling<br/>e aeroportos]
    P2 --> P3[3 · Comando único]
    P3 --> P4[4 · Painel]
    P4 --> P5[5 · Flightradar24]
    P5 --> P6[6 · AeroAPI<br/>conferência]
    P6 --> P7[7 · Semana com<br/>dados reais]
    K([Matheus cria as contas<br/>das APIs]) -.-> P5
```

Os pacotes 1 a 4 não precisam de nenhuma conta. Quando o pacote 5 começar, as chaves já
precisam estar no `.env`.

## 1 · Ciclo de alertas

Junta as peças que já existem: a cada ciclo, busca os voos no provedor, grava o que veio,
roda o motor de detecção e grava o resultado. Rodar o mesmo ciclo duas vezes não duplica nada,
e o worker retoma de onde parou depois de reiniciar.

```mermaid
flowchart TD
    A[A cada 15 min] --> B[Provedor: voos da Vueling no ar]
    B --> C[Grava o voo, o que o provedor disse e as posições]
    C --> D[Motor de detecção]
    D --> E{Mudou alguma coisa?}
    E -- Sim --> F[Grava o evento, o histórico e o alerta]
    E -- Não --> G[Nada a gravar]
    F --> H[Encerra eventos 3 h sem dados - D16]
    G --> H
    H --> I[Registra o ciclo: horário, contagens e erros]
```

**Situação:** feito (`app/alerts/cycle.py`). Por enquanto cada voo tem no máximo uma
ocorrência; uma segunda diversão no mesmo voo fica para depois do MVP.

**Entrega:** o worker roda com o simulador, e o banco fica com os alertas corretos dos
cenários. **Testes:** ciclo repetido sem duplicar e reinício no meio de um evento (Q26).

## 2 · Simulador Vueling e aeroportos

Troca os cenários de teste para voos fictícios da Vueling, com hub em Barcelona, e carrega
o cadastro de aeroportos do OurAirports. Só aeroportos grandes e médios podem ser alternado
candidato (Q9).

```mermaid
flowchart TD
    A[Arquivo do OurAirports] --> B{Aeroporto grande ou médio,<br/>com código ICAO?}
    B -- Sim --> C[Tabela de aeroportos]
    B -- Não --> D[Ignora]
    C --> E[Cenários Vueling:<br/>normal, espera, desvio, retorno,<br/>troca de alternado, confirmação tardia,<br/>parada e segue]
    E --> F[Motor de detecção]
```

**Situação:** feito. Para carregar os aeroportos: `python scripts/load_airports.py`.

**Entrega:** `scripts/load_airports` (sem chave, arquivo público) e os 7 cenários com rotas da
Vueling, como Barcelona → Paris, Madri → Palma e Barcelona → Londres.

## 3 · Comando único

Um comando sobe tudo e outro para tudo (Q13, Q15). O monitor só roda enquanto o Matheus
quiser. As lacunas com o Mac desligado são aceitas (Q14).

```mermaid
flowchart LR
    A[scripts/start.sh] --> B[Docker Compose:<br/>banco, worker, API, painel]
    B --> C[Migrações do banco]
    C --> D[Painel em localhost:8501]
    E[scripts/stop.sh] --> F[Para tudo; os dados ficam]
```

**Situação:** feito ([como rodar localmente](rodar-localmente.md)). Ainda não testado num Mac.

**Entrega:** os dois scripts, imagens que funcionam em Mac com chip Apple (Q10) e o guia curto
"como rodar localmente" (Q33).

## 4 · Painel

```mermaid
flowchart TD
    A[Painel, atualiza a cada 1 min] --> B[Contador de voos acompanhados]
    A --> C[Lista de alertas ativos + mapa ao lado]
    C --> D{Dado com mais de 30 min?}
    D -- Sim --> E[Destaca: 'atualizado há X min']
    D -- Não --> F[Mostra 'atualizado há X min']
    C --> G[Detalhe do alerta:<br/>trilha no mapa, aeroportos, linha do tempo,<br/>faixa de confiança]
    A --> H[Histórico: tudo, com filtro<br/>por data e companhia]
```

**Situação:** feito ([telas do painel](telas-do-painel.md)).

**Entrega:** os endpoints da API que o painel usa (alertas ativos, detalhe e histórico) e a
tela em Streamlit. Mostra só alertas, nada de voos sem alerta (Q20), e não tem exportação
para CSV (Q22). Inclui o guia curto "telas do painel" (Q33).

## 5 · Flightradar24 Explorer (fonte principal)

```mermaid
flowchart TD
    A[Chave FR24_API_TOKEN no .env] --> B[Busca voos da Vueling no ar]
    B --> C[Busca as posições de cada voo]
    C --> D[Traduz para o modelo do sistema:<br/>destino informado, pouso real, horários em UTC]
    D --> E[Ciclo de alertas]
    B --> F[Conta os créditos gastos no ciclo]
```

**Situação:** feito, falta validar com o token de sandbox do Matheus (`python -m app.providers.fr24.check`).

**Entrega:** o adapter com `PROVIDER=flightradar24`. Primeiro ele é validado com o token de
sandbox (`FR24_ENV=sandbox`: dados fixos, sem custo) e só depois roda em produção. Os testes usam respostas gravadas, sem
chamar a API. **Atenção:** o Flightradar24 não tem um aviso explícito de diversão; o sinal vem
do destino informado ser diferente do planejado (D9). Falta confirmar se esse campo muda
durante o voo.

## 6 · AeroAPI Personal (conferência)

```mermaid
flowchart TD
    A[Alerta aberto pelo Flightradar24<br/>ou pela trajetória] --> B[Consulta o voo no AeroAPI]
    B --> C{AeroAPI marca diverted?}
    C -- Sim --> D[Registra quando o aviso chegou<br/>em cada provedor]
    C -- Não --> E[Registra a divergência]
```

**Entrega:** o adapter com a chave `AEROAPI_KEY` no `.env`. Ele só consulta os voos que já
têm alerta, para ficar dentro dos US$ 5 grátis por mês. O resultado serve para comparar os
provedores, não para abrir alertas.

## 7 · Semana com dados reais

Roda o monitor por uma semana com o Flightradar24, confere à mão cada alerta e ajusta os
limites da detecção (D10).

## Fora do MVP

Atrasos e cancelamentos (Q8), exportação para CSV (Q22), teto automático de gasto (Q3),
antena Wingbits, AWS (D25) e o catálogo formal de requisitos (Q32).
