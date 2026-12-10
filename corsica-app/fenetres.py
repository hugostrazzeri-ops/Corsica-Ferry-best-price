"""Fenêtres de dates suivies (source unique pour les collecteurs et les exports)."""
from datetime import date, timedelta

ALLER_CIBLE = date(2027, 7, 19)
RETOUR_MAX = date(2027, 8, 7)
ALLER = [ALLER_CIBLE + timedelta(days=i) for i in range(-3, 4)]      # 16 → 22 juillet
RETOUR = [RETOUR_MAX - timedelta(days=i) for i in range(4, -1, -1)]  # 3 → 7 août
SOIR = '18:00'  # traversée du soir : départ à partir de cette heure


def dans_fenetre(sens, jour_iso):
    return date.fromisoformat(jour_iso) in (ALLER if sens == 'aller' else RETOUR)
