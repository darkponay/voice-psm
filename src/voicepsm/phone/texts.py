"""What PSM itself says on the phones, in their four languages. The names of the menus and of the services are shown as the
administrator typed them.

Every language has the same keys (tests/test_phone.py checks them), all in ISO 8859-1, which every model shows. The
names of the softkeys have 8 characters at most. The German and the Spanish wait for the eyes of a native speaker.
"""

from __future__ import annotations

LANGUAGES = {"en": "English", "fr": "French", "de": "German", "es": "Spanish"}

TEXTS = {
    "en": {
        "list": "List", "update": "Update", "exit": "Exit",
        "denied_title": "Access denied", "denied": "This phone may not open this service.",
        "wait_title": "Not available now", "starting": "The service is starting. Try again in a moment.",
        "no_address": "CUCM does not say yet where this phone is. Try again in a moment.",
        "gone_title": "Deleted", "gone": "This menu or this service no longer exists.",
        "empty": "This menu is empty.", "no_picture": "This phone does not show pictures.",
        "no_weather": "The weather is not available now. Try again later.",
        "now": "Now", "colon": ":", "touch": "Touch the picture",
        "days": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
        "earlier": "Earlier", "later": "Later", "closer": "Zoom +", "wider": "Zoom -",
        "no_satellite": "The satellite picture is not available now. Try again later.",
        "weather": "Weather", "graph": "Graph", "hours": "Hours", "wind": "Wind", "satellite": "Sat. Map", "decimal": ".",
        "temperature": "Temperature", "water": "Rain, snow", "gusts": "Gusts",
        "clear": "Clear", "partly": "Partly cloudy", "cloudy": "Cloudy", "fog": "Fog", "drizzle": "Drizzle", "rain": "Rain",
        "ice": "Freezing rain", "snow": "Snow", "showers": "Showers", "storm": "Thunderstorm",
    },
    "fr": {
        "list": "Liste", "update": "Actual.", "exit": "Quitter",
        "denied_title": "Accès refusé", "denied": "Ce téléphone n'a pas accès à ce service.",
        "wait_title": "Indisponible", "starting": "Le service démarre. Réessayez dans un instant.",
        "no_address": "CUCM ne dit pas encore où est ce téléphone. Réessayez dans un instant.",
        "gone_title": "Supprimé", "gone": "Ce menu ou ce service n'existe plus.",
        "empty": "Ce menu est vide.", "no_picture": "Ce téléphone n'affiche pas les images.",
        "no_weather": "La météo n'est pas disponible. Réessayez plus tard.",
        "now": "Actuel", "colon": " :", "touch": "Touchez l'image",
        "days": ("lun", "mar", "mer", "jeu", "ven", "sam", "dim"),
        "earlier": "Avant", "later": "Après", "closer": "Zoom +", "wider": "Zoom -",
        "no_satellite": "L'image satellite n'est pas disponible. Réessayez plus tard.",
        "weather": "Météo", "graph": "Graphe", "hours": "Heures", "wind": "Vent", "satellite": "Sat.", "decimal": ",",
        "temperature": "Température", "water": "Pluie, neige", "gusts": "Rafales",
        "clear": "Ciel clair", "partly": "Éclaircies", "cloudy": "Couvert", "fog": "Brouillard", "drizzle": "Bruine",
        "rain": "Pluie", "ice": "Pluie verglaçante", "snow": "Neige", "showers": "Averses", "storm": "Orage",
    },
    "de": {
        "list": "Liste", "update": "Aktual.", "exit": "Beenden",
        "denied_title": "Zugriff verweigert", "denied": "Dieses Telefon darf diesen Dienst nicht öffnen.",
        "wait_title": "Nicht verfügbar", "starting": "Der Dienst startet. Bitte gleich noch einmal versuchen.",
        "no_address": "CUCM meldet noch nicht, wo dieses Telefon ist. Bitte gleich noch einmal versuchen.",
        "gone_title": "Gelöscht", "gone": "Dieses Menü oder dieser Dienst existiert nicht mehr.",
        "empty": "Dieses Menü ist leer.", "no_picture": "Dieses Telefon zeigt keine Bilder.",
        "no_weather": "Das Wetter ist nicht verfügbar. Bitte später noch einmal versuchen.",
        "now": "Jetzt", "colon": ":", "touch": "Bild berühren",
        "days": ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"),
        "earlier": "Früher", "later": "Später", "closer": "Zoom +", "wider": "Zoom -",
        "no_satellite": "Das Satellitenbild ist nicht verfügbar. Bitte später noch einmal versuchen.",
        "weather": "Wetter", "graph": "Grafik", "hours": "Stunden", "wind": "Wind", "satellite": "Satellit", "decimal": ",",
        "temperature": "Temperatur", "water": "Regen, Schnee", "gusts": "Böen",
        "clear": "Klar", "partly": "Wolkig", "cloudy": "Bedeckt", "fog": "Nebel", "drizzle": "Nieselregen", "rain": "Regen",
        "ice": "Gefrierender Regen", "snow": "Schnee", "showers": "Schauer", "storm": "Gewitter",
    },
    "es": {
        "list": "Lista", "update": "Actual.", "exit": "Salir",
        "denied_title": "Acceso denegado", "denied": "Este teléfono no puede abrir este servicio.",
        "wait_title": "No disponible", "starting": "El servicio se está iniciando. Inténtelo de nuevo en un momento.",
        "no_address": "CUCM todavía no indica dónde está este teléfono. Inténtelo de nuevo en un momento.",
        "gone_title": "Eliminado", "gone": "Este menú o este servicio ya no existe.",
        "empty": "Este menú está vacío.", "no_picture": "Este teléfono no muestra imágenes.",
        "no_weather": "El tiempo no está disponible. Inténtelo más tarde.",
        "now": "Ahora", "colon": ":", "touch": "Toque la imagen",
        "days": ("lun", "mar", "mié", "jue", "vie", "sáb", "dom"),
        "earlier": "Antes", "later": "Después", "closer": "Zoom +", "wider": "Zoom -",
        "no_satellite": "La imagen de satélite no está disponible. Inténtelo más tarde.",
        "weather": "Tiempo", "graph": "Gráfico", "hours": "Horas", "wind": "Viento", "satellite": "Satélite", "decimal": ",",
        "temperature": "Temperatura", "water": "Lluvia, nieve", "gusts": "Rachas",
        "clear": "Despejado", "partly": "Nubes y claros", "cloudy": "Nublado", "fog": "Niebla", "drizzle": "Llovizna",
        "rain": "Lluvia", "ice": "Lluvia helada", "snow": "Nieve", "showers": "Chubascos", "storm": "Tormenta",
    },
}


def language(locale: str, otherwise: str) -> str:
    """The language of a phone, from its User Locale in CUCM ("fr_FR", "de_DE")."""
    found = locale[:2].lower()
    return found if found in TEXTS else otherwise
