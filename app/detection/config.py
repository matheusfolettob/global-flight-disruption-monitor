"""Parâmetros das regras de detecção.

Valores PROVISÓRIOS, calibrados apenas com os cenários do simulador. O arquivo
mestre deixa os thresholds como decisão em aberto até haver dados reais.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class DetectionConfig:
    trend_window_minutes: int = 6
    """Janela de posições recentes usada para avaliar a tendência da trajetória."""

    min_receding_nm: float = 4.0
    """Quanto a distância ao destino planejado precisa crescer na janela."""

    min_distance_from_origin_nm: float = 15.0
    """Ignora a fase de decolagem/subida (rotas de saída podem se afastar do destino)."""

    candidate_max_distance_nm: float = 200.0
    """Aeroportos mais distantes que isso não são considerados candidatos."""

    candidate_max_bearing_offset_deg: float = 35.0
    """Diferença máxima entre o rumo da aeronave e o rumo até o candidato."""

    landing_radius_nm: float = 3.0
    """Aeronave no solo a menos disso de um aeroporto é considerada junto a ele."""

    base_inferred_confidence: float = 0.5
    max_inferred_confidence: float = 0.85
    ground_contact_confidence: float = 0.9
    """Confiança quando a aeronave está no solo junto a outro aeroporto, sem confirmação."""
