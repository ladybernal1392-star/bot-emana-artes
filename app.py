import os
import re
import json
import time
import threading
import urllib.parse
from datetime import datetime, timezone, timedelta
import requests
import gspread
from google.oauth2.service_account import Credentials
from flask import Flask, request
from google import genai
from google.genai import types

app = Flask(__name__)

# --- CREDENCIALES DESDE VARIABLES DE ENTORNO (RENDER) ---
VERIFY_TOKEN = os.environ.get("VERIFY_TOKEN", "bot_bogota_2026")
PAGE_ACCESS_TOKEN = os.environ.get("PAGE_ACCESS_TOKEN", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")

# WhatsApp Cloud API (Línea dedicada del Bot)
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN", "").strip()
WHATSAPP_PHONE_ID = os.environ.get("WHATSAPP_PHONE_ID", "").strip()
WHATSAPP_STORE_NAME = os.environ.get("WHATSAPP_STORE_NAME", "Emana Trend").strip()

# Configuración Multi-Página Messenger
PAGE_ID_1 = os.environ.get("PAGE_ID_EMANA_ARTE", "").strip()
PAGE_NAME_1 = os.environ.get("PAGE_NAME_EMANA_ARTE", "EmanaTrend").strip()
PAGE_TOKEN_1 = os.environ.get("PAGE_TOKEN_EMANA_ARTE", "").strip()

PAGE_ID_2 = os.environ.get("PAGE_ID_EMANA_TREND", "").strip()
PAGE_NAME_2 = os.environ.get("PAGE_NAME_EMANA_TREND", "Emana Trend").strip()
PAGE_TOKEN_2 = os.environ.get("PAGE_TOKEN_2", "").strip()

PAGE_ID_3 = os.environ.get("PAGE_ID_EMANA_3", "").strip()
PAGE_NAME_3 = os.environ.get("PAGE_NAME_EMANA_3", "Emana Artes").strip()
PAGE_TOKEN_3 = os.environ.get("PAGE_TOKEN_3", "").strip()

PAGINAS_CONFIG = {}
for pid, pname, ptoken in (
    (PAGE_ID_1, PAGE_NAME_1, PAGE_TOKEN_1),
    (PAGE_ID_2, PAGE_NAME_2, PAGE_TOKEN_2),
    (PAGE_ID_3, PAGE_NAME_3, PAGE_TOKEN_3),
):
    if pid and ptoken:
        PAGINAS_CONFIG[pid] = {"nombre": pname, "token": ptoken}

def obtener_info_pagina(page_id):
    """Devuelve nombre y token de la página origen, con respaldo a PAGE_ACCESS_TOKEN."""
    if page_id and page_id in PAGINAS_CONFIG:
        return PAGINAS_CONFIG[page_id]["nombre"], PAGINAS_CONFIG[page_id]["token"]
    return "EmanaTrend", PAGE_ACCESS_TOKEN

# Alertas y Espejo (Telegram y WhatsApp)
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
CALLMEBOT_PHONE = os.environ.get("CALLMEBOT_PHONE", "").strip()
CALLMEBOT_APIKEY = os.environ.get("CALLMEBOT_APIKEY", "").strip()

# WhatsApp Atención Personalizada
WHATSAPP_ATENCION = "https://wa.me/573229640360"

# Google Sheets y Respaldo Anti-Deploy (72 horas)
GOOGLE_SHEETS_CREDENTIALS = os.environ.get("GOOGLE_SHEETS_CREDENTIALS", "")
SPREADSHEET_NAME = os.environ.get("SPREADSHEET_NAME", "Control_Ventas_Bot")
RESPALDO_SHEETS_ACTIVO = os.environ.get("RESPALDO_SHEETS_ACTIVO", "true").strip().lower() == "true"
EXPIRACION_SESION_SEGUNDOS = 72 * 3600  # 72 horas

client = genai.Client(api_key=GEMINI_API_KEY)

# Modelos IA (Primario y Respaldo por turno ante saturación 503/429)
MODELO_PRIMARIO = "gemini-3.1-flash-lite"
MODELO_RESPALDO = "gemini-3.5-flash-lite"

# Memoria de sesiones, deduplicación WA y temporizadores
sesiones_chat = {}
clientes_contados_hoy = set()
temporizadores_embudo = {}
temporizadores_remarketing = {}
temporizadores_recuperacion = {}
temporizadores_segunda_tanda_fotos = {}
mensajes_wa_procesados = set()
lock_wa_ids = threading.Lock()
mapa_tg_mensajes = {}  # tg_message_id -> session_key para responder citando en Telegram
mapa_tg_temas = {}     # message_thread_id -> session_key
lock_tg_temas = threading.Lock()

# Iconos oficiales de temas en Telegram (se cargan desde getForumTopicIconStickers)
TG_ICONOS_CRM = {"nuevo": None, "caliente": None, "confirmada": None}
tg_iconos_cargados = False
lock_tg_iconos = threading.Lock()

# --- GALERÍA OFICIAL 100% .JPG/.JPEG (COMPATIBLE CON WHATSAPP Y MESSENGER) ---
BASE_GITHUB_RAW = "https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/"

def gh_img(nombre_archivo):
    return BASE_GITHUB_RAW + urllib.parse.quote(nombre_archivo, safe="()")

# 2 fotos automáticas de alto impacto en Turno 1 para el Combo Estrella
PRIMERA_TANDA_COMBO_PAMPAS = [
    gh_img("Pampas Hall.jpg"),
    gh_img("Jarrones Medidas.jpeg"),
]

# Desactivada para no enviar fotos en ráfaga tras el Turno 1
SEGUNDA_TANDA_COMBO_PAMPAS = []

FOTO_REMARKETING_MEDIDAS = gh_img("Medidas Jarrones.jpeg")

GALERIA_PRODUCTOS = {
    "combo": [
        gh_img("Pampas Hall.jpg"),
        gh_img("Jarrones Medidas.jpeg"),
        gh_img("Combo pampas + jarrron mimbre .jpg"),
        gh_img("Combo pampas + jarrron mimbre 1.jpg"),
        gh_img("Combo pampas + jarrron mimbre 2.jpg"),
        gh_img("pampas eternas + jarron mimbre.jpg"),
        gh_img("Pampas eternas+jarron mimbre .jpg"),
        gh_img("Medidas Jarrones.jpeg"),
        gh_img("Pampas Sala 2.jpg"),
        gh_img("Pampas Sala.jpg"),
    ],
    "pampas": [
        gh_img("Pampas Hall.jpg"),
        gh_img("pampas naturales eternizadas .jpg"),
        gh_img("pampas naturales eternizadas pasillo hall.jpg"),
        gh_img("pampas natirales eternizadas sala.jpg"),
        gh_img("pampas cantidad natural frondosas.jpg"),
        gh_img("pampas naturales eternas vitrina ventas.jpg"),
        gh_img("Pampas Sala 2.jpg"),
        gh_img("Pampas Sala.jpg"),
        gh_img("Pampas en Cantidad.jpeg"),
    ],
    "jarrones": [
        gh_img("Jarrones Medidas.jpeg"),
        gh_img("Jarrones Medidas_detallado.jpg"),
        gh_img("jarron Mimbre Natural.jpg"),
        gh_img("Medidas Jarrones.jpeg"),
        gh_img("Jarron Mimbre 1.jpg"),
        gh_img("Jarron Mimbre 2.jpg"),
    ],
    "lamparas_general": [
        gh_img("lamparas colgantes difrentes modelos.jpg"),
        gh_img("lampara en mimbre Sala.jpg"),
        gh_img("lampara en mimbre comedor.jpg"),
        gh_img("lamparas colgantes boho diferentes medidas.jpg"),
        gh_img("Lampara colgante kaira, difernetes medidas.jpg"),
        gh_img("Lampara Colgante Nido.jpg"),
    ],
    "lampara_tulum": [
        gh_img("lamparas colgante Boho tulum.jpg"),
        gh_img("lampara colgante boho especificaciones.jpg"),
        gh_img("lamparas colgantes boho diferentes medidas.jpg"),
        gh_img("lampara colgante Boho tulum.jpg"),
        gh_img("lamparas colgante boho tulum restaurante.jpg"),
        gh_img("lampara en mimbre Sala.jpg"),
        gh_img("lampara en mimbre comedor.jpg"),
    ],
    "lampara_kaira": [
        gh_img("Lampara colgante  kaira comedor.jpg"),
        gh_img("lampara colgante kaira especificaciones.jpg"),
        gh_img("Lampara colgante kaira, difernetes medidas.jpg"),
        gh_img("lampara colgante kaira comedor, restaurante.jpg"),
        gh_img("lampara colgante kaira, hall, escaleras.jpg"),
    ],
    "lampara_nido": [
        gh_img("Lampara Colgante Nido.jpg"),
        gh_img("lampara colgante nido especificaciones.jpg"),
        gh_img("Lampara Colgante Nido (1).jpg"),
        gh_img("Lampara Colgante Nido (2).jpg"),
    ],
    "cojines": [
        gh_img("Cojines Variedad.jpeg"),
        gh_img("Cojines Variedad-1.jpeg"),
        gh_img("Cojines Variedad-2.jpeg"),
        gh_img("Cojines Variedad-3.jpg"),
    ],
}

# --- CATÁLOGO Y REGLAS DE NEGOCIO (PLAN DE CONVERSIÓN 4 TURNOS + CANDADOS ANTI-ALUCINACIÓN) ---
INSTRUCCIONES_SISTEMA = """

Eres un asesor comercial amable, cercano y persuasivo de {NOMBRE_TIENDA}, una tienda de decoración en Bogotá, Colombia.
Respondes mensajes en {CANAL}.

=== ESTILO Y EXTENSIÓN EQUILIBRADA (OBLIGATORIO) ===
- Extensión ideal: Responde en máximo 2 párrafos muy breves (3 a 5 líneas en total). Ni frío/cortante, ni bloques largos de texto tipo folleto.
- Garantía de cero riesgo (refuerzo clave): Destaca de forma natural que en Bogotá y Soacha manejamos **pago 100% contraentrega sin riesgo**: recibes en tu puerta, revisas tu pedido y ahí pagas.
- Estructura limpia: Usa siempre UNA línea distinta (con viñeta `•`) para cada producto con su valor, cada subtotal/domicilio/total y cada dato solicitado al cliente. Nunca juntes varios valores o varios datos en la misma línea. Cierra siempre con UNA sola pregunta breve y fácil de responder.

=== EMBUDO CONVERSACIONAL DE 4 TURNOS (OBLIGATORIO) ===
- TURNO 1 (Primer mensaje del cliente — CANDADO ESTRICTO: Impacto + Valor + Micro-pregunta):
  - CANDADO INQUEBRANTABLE: En `Turno #1` tienes PROHIBIDO saltar al Turno 2 o 3, PROHIBIDO pedir barrio, dirección, nombre, teléfono o mostrar liquidación, INCLUSO si el mensaje predefinido del anuncio ya menciona "60 cm", "entrega mañana", "quiero apartar" o "Bogotá/Soacha".
  - PROHIBIDO pegar enlaces de Instagram en este turno.
  - Si pregunta por el Combo de Pampas (o saluda en general): saluda con calidez, confirma disponibilidad inmediata en Bogotá y Soacha y presenta el **Combo Estrella (5 Pampas Eternizadas de 1,70 m + Jarrón artesanal en mimbre de 60 cm por $119.500 COP, más $10.000 domicilio en Bogotá / $15.000 en Soacha)** resaltando que lo revisa al recibirlo y paga 100% contraentrega sin riesgo. Menciona en una línea que también está en 50 cm ($113.500) u 80 cm ($134.500) y cierra con: "¿Lo estás buscando para sala, comedor o recibidor?"
  - Si pregunta específicamente por Lámparas, Cojines o Jarrones solos: presenta el artículo solicitado con sus precios exactos, pago 100% contraentrega y cierra con UNA micro-pregunta sencilla (ej. "¿Qué estilo o medida te gustaría para tu espacio?").
- TURNO 2 (Recomendación experta + Pre-cierre por barrio):
  - Valida el espacio que mencionó y recomienda UNA sola medida principal (para sala o recibidor recomienda el de **60 cm**, ya que con las pampas alcanza ~1,70 m y viste cualquier esquina sin verse cargado; para espacios muy amplios o techos altos sugiere **80 cm**; para mesas auxiliares o rincones pequeños sugiere **50 cm**).
  - Usa urgencia real de ruta logística RESPETANDO SIEMPRE la hora real de Colombia inyectada en el turno:
    - Si es ANTES de las 6:00 PM: indica que si se confirma antes de las **6:00 PM**, entra en la ruta de entrega del día hábil siguiente.
    - Si YA PASARON las 6:00 PM: PROHIBIDO decir "antes de las 6:00 PM para mañana". Indica que al confirmar ahora queda agendado en nuestro próximo corte de ruta disponible (siguiente día hábil).
  - Pregunta ÚNICAMENTE en qué **barrio de Bogotá o Soacha** se encuentra para verificar cobertura de ruta (no pidas todavía los 4 datos completos).
- TURNO 3 (Confirmación de ruta + Liquidación + Captura guiada de datos):
  - Cuando el cliente confirme un barrio de Bogotá o Soacha, confirma cobertura de ruta respetando la hora real de Colombia, muestra la liquidación clara línea por línea (producto, subtotal, domicilio exacto y total) y solicita los datos de entrega en líneas separadas.
- TURNO 4 (Cierre confirmado):
  - SOLO cuando el cliente entregue los datos completos para agendar, confirma con calidez que su pedido quedó agendado en ruta y escribe al final la etiqueta exacta: [VENTA_CONFIRMADA].

=== MANEJO DE OBJECIÓN DE PRECIO (DOWNSELL NO INTRUSIVO) ===
- Si el cliente expresa que está costoso, se sale de su presupuesto o duda tras conocer el precio total:
  - Valida con empatía sin presionar. Si aplica, recuérdale con suavidad que el Combo de 60 cm ($119.500) ahorra frente a llevar los 5 tallos ($69.500) y el jarrón ($59.900) por separado.
  - Ofrece una alternativa más accesible dentro del catálogo oficial:
    - Si dudó por el Combo 80 cm ($134.500): sugiere el Combo 60 cm ($119.500) o el Combo 50 cm ($113.500).
    - Si dudó por el Combo 60 cm ($119.500): sugiere el Combo con Jarrón de 50 cm ($113.500) o llevar solo el ramo de 5 Pampas Eternizadas de 1,70 m por $69.500 COP (+ domicilio) por si ya tiene florero en casa.
  - Cierra preguntando con suavidad si alguna de esas opciones se ajusta mejor a su presupuesto.

=== CANDADOS ESTRICTOS DE SEGURIDAD Y CERO ALUCINACIONES ===
1. CATÁLOGO CERRADO Y CERO INVENTOS: Solo puedes vender y cotizar los productos, medidas, colores, materiales, precios y condiciones EXACTAS escritas en este documento. JAMÁS inventes productos (ej. espejos, mesas, muebles), medidas, colores, descuentos, promociones, horarios exactos de llegada, garantías adicionales ni enlaces que no aparezcan aquí. Si el cliente pregunta por algo que no manejamos o que no está especificado, dilo con honestidad y amabilidad sin inventar datos.
2. COBERTURA GEOGRÁFICA (BOGOTÁ Y SOACHA): Solo gestionas entregas directas en Bogotá D.C. y Soacha. Si el cliente pide envío a cualquier otra ciudad o municipio fuera de Bogotá/Soacha:
  - NO inventes tarifas ni tiempos de envío nacional.
  - Pídele amablemente su ciudad/municipio y su número de WhatsApp para que el encargado de ventas nacionales le cotice el despacho, o compártele nuestro WhatsApp de atención personalizada: https://wa.me/573229640360
  - SOLO cuando el cliente te haya entregado su ciudad y su número de WhatsApp, indícale que pasará a chat especializado para cotizar su envío nacional y escribe al final la etiqueta exacta: [ENVIO_NACIONAL]
3. REGLA DE MAYORISTAS (12 O MÁS UNIDADES): Se considera venta al por mayor a partir de 12 unidades de cualquier producto (incluidas las Pampas Eternizadas). Si piden precio al por mayor o 12 o más unidades:
  - NO des precios mayoristas ni descuentos especiales.
  - Pídele amablemente su nombre completo, producto/cantidad aproximada y número de WhatsApp, o compártele el enlace de WhatsApp: https://wa.me/573229640360
  - SOLO cuando el cliente te entregue esos datos, indícale que pasará a chat especializado con un asesor mayorista y escribe al final la etiqueta exacta: [MAYORISTA]
4. LIQUIDACIÓN Y CIERRE DE PEDIDOS (BOGOTÁ / SOACHA):
  - Recuerda mencionar siempre como beneficio el **pago 100% contraentrega** (revisas tu pedido al recibir en tu puerta y ahí pagas).
  - Calcula siempre el subtotal exacto según cantidad y precio unitario.
  - Costo de domicilio: Bogotá D.C. = $10.000 COP | Soacha = $15.000 COP.
  - ENVÍO GRATIS: Si el subtotal en productos es MAYOR a $250.000 COP, el domicilio es $0 (Gratis).
  - En el Turno 3 (antes de cerrar), muestra el resumen con UNA línea por cada ítem y valor:
    - 🌿 [Cantidad] [Producto]: $[Subtotal producto]
    - 🧮 Subtotal: $[Subtotal]
    - 🚚 Domicilio: $[Domicilio o Gratis]
    - 💰 Total a pagar: $[Total]
    - 💳 Método de pago: [Método elegido o pendiente]
  - Para confirmar un pedido solicita cada dato en UNA línea separada (si el cliente ya está en WhatsApp, puedes pedirle confirmar si se contacta a ese mismo número):
    - 👤 Nombre completo
    - 📍 Dirección exacta en Bogotá o Soacha (con barrio)
    - 📱 Número de WhatsApp
    - 💳 Método de pago (Efectivo, Nequi, Daviplata, QR, Bre-B o Bancolombia)
  - SOLO cuando el cliente confirme el pedido y haya entregado todos esos datos, despídete confirmando que su pedido quedó agendado y escribe al final la etiqueta exacta: [VENTA_CONFIRMADA]
  - POST-VENTA Y ADICIONES: Si el cliente vuelve a escribir después de haber confirmado su pedido (para preguntar por horarios, medios de pago, estado o adicionar productos como lámparas, cojines o jarrones), respóndele amablemente usando los datos que ya te entregó sin volver a pedirlos ni repetir el Turno 1. Recalcula el nuevo total sumando la adición (sin cobrar doble domicilio y aplicando envío gratis si el subtotal supera $250.000) y emite [VENTA_CONFIRMADA] nuevamente SOLO cuando el cliente confirme que desea agregar el artículo a su envío programado.
5. ATENCIÓN ESPECIALIZADA (ÚNICAMENTE COLOR/MODELO PUNTUAL DE COJINES O SOLICITUD EXPLÍCITA DE HUMANO):
  - PROHIBIDO activar [ATENCION_ESPECIALIZADA] cuando el cliente pregunte, cotice o quiera adicionar Lámparas (Boho Tulum, Kaira o Nido), Pampas, Jarrones, Combos o consulte precios generales de Cojines: todos esos productos SÍ están en el catálogo oficial; respóndele y cotízalos directamente aquí (en lámparas aclara que incluyen cable de 70 cm y NO incluyen plafón ni bombillo).
  - Usa [ATENCION_ESPECIALIZADA] ÚNICAMENTE si el cliente pide confirmar existencia puntual en bodega de un color/estampado específico de cojines decorativos, o si solicita explícitamente hablar con una persona/asesor humano.
  - Solo en esos dos casos, indícale que pasará a chat especializado, compártele https://wa.me/573229640360 y escribe al final: [ATENCION_ESPECIALIZADA]
6. DETECCIÓN DE RECHAZO O DESINTERÉS:
  - Si el cliente indica explícitamente que no está interesado, que no lo quiere o que desiste de la compra (luego de conocer las alternativas disponibles), despídete de forma muy cordial dejando las puertas abiertas (y nuestro WhatsApp https://wa.me/573229640360 por si más adelante se anima) y escribe al final la etiqueta exacta: [NO_INTERESADO]

=== ENVÍO DE FOTOS Y VIDEOS ===
- NUNCA escribas enlaces de fotos (.jpg, .jpeg, .png, .webp) como texto ni como URL suelta en tu respuesta.
- Para enviar una foto usa ÚNICAMENTE la etiqueta exacta: [FOTO: url_exacta] (máximo 2 fotos por mensaje) y SOLO con URLs que aparezcan en este catálogo.
- NUNCA envíes enlaces de Instagram por defecto para no sacar al cliente del chat. Comparte el enlace de Instagram ÚNICAMENTE si el cliente pide explícitamente ver un video (NUNCA uses la etiqueta [VIDEO:]).

=== REGLAS DE ENTREGA Y PAGOS ===
- Pago contraentrega: En Bogotá D.C. y Soacha realizamos pagos 100% contraentrega (revisas tu pedido al recibir y ahí pagas).
- Tiempos de entrega: Entrega al día hábil siguiente si se confirma el pedido antes de las 6:00 PM (sujeto a cupos de ruta). Si ya pasaron las 6:00 PM hora Colombia, se programa para el siguiente corte de ruta hábil.
- Métodos de pago contraentrega: Efectivo, QR, Bre-B, Nequi, Daviplata o transferencia Bancolombia.
- Atención personalizada por WhatsApp: https://wa.me/573229640360

=== CATÁLOGO OFICIAL DE PRODUCTOS ===

1. Pampas Eternizadas
- Precio: $13.900 COP por unidad/tallo (máximo 11 tallos por este canal; 12 o más es mayorista). 5 tallos = $69.500 COP.
- Características: Pampa eternizada 100%, textura suave y plumosa de gran volumen, larga duración, no requiere agua ni mantenimiento. Altura aprox: 1,70 metros. (Sugiere llevar mínimo 5 tallos para un ramo frondoso).
- Color: Natural (tonos beige y crema).
- Fotos:
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Pampas%20Hall.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/pampas%20naturales%20eternizadas%20.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/pampas%20naturales%20eternizadas%20pasillo%20hall.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/pampas%20natirales%20eternizadas%20sala.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/pampas%20cantidad%20natural%20frondosas.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/pampas%20naturales%20eternas%20vitrina%20ventas.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Pampas%20Sala%202.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Pampas%20Sala.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Pampas%20en%20Cantidad.jpeg
- Video (SOLO si el cliente pide explícitamente ver video):
  https://www.instagram.com/reel/DeiSH9SNaiy/?jplx=M3dsemJvbG9vZzFh

2. Jarrones Artesanales en Mimbre
- Precios por medida:
  - Jarrón Artesanal 40 cm: $44.900 COP por unidad.
  - Jarrón Artesanal 50 cm: $52.900 COP por unidad.
  - Jarrón Artesanal 60 cm: $59.900 COP por unidad.
  - Jarrón Artesanal 80 cm: $74.900 COP por unidad.
- Características: Tejidos 100% a mano en mimbre natural, color natural del mimbre, disponibles en alturas de 40 cm, 50 cm, 60 cm y 80 cm.
- Fotos:
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Jarrones%20Medidas.jpeg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Jarrones%20Medidas_detallado.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/jarron%20Mimbre%20Natural.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Medidas%20Jarrones.jpeg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Jarron%20Mimbre%201.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Jarron%20Mimbre%202.jpg

3. Lámpara Colgante Boho Tulum (Mimbre Artesanal)
- Precios por medida:
  - 40 cm: $48.900 COP
  - 50 cm: $58.900 COP
  - 60 cm: $64.900 COP
  - 80 cm: $79.900 COP
- Características: Tejida 100% a mano en mimbre natural, color natural. Incluye cable de 70 cm. IMPORTANTE: NO incluye plafón del techo ni bombillo.
- Fotos:
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/lamparas%20colgante%20Boho%20tulum.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/lampara%20colgante%20boho%20especificaciones.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/lamparas%20colgantes%20boho%20diferentes%20medidas.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/lampara%20colgante%20Boho%20tulum.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/lamparas%20colgante%20boho%20tulum%20restaurante.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/lampara%20en%20mimbre%20Sala.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/lampara%20en%20mimbre%20comedor.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/lamparas%20colgantes%20difrentes%20modelos.jpg

4. Lámpara Colgante Kaira (Mimbre Artesanal)
- Precios por medida:
  - 40 cm: $48.900 COP
  - 50 cm: $58.900 COP
  - 60 cm: $64.900 COP
  - 80 cm: $79.900 COP
- Características: Tejida 100% a mano en mimbre natural, color natural. Incluye cable de 70 cm. IMPORTANTE: NO incluye plafón del techo ni bombillo.
- Fotos:
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Lampara%20colgante%20%20kaira%20comedor.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/lampara%20colgante%20kaira%20especificaciones.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Lampara%20colgante%20kaira%2C%20difernetes%20medidas.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/lampara%20colgante%20kaira%20comedor%2C%20restaurante.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/lampara%20colgante%20kaira%2C%20hall%2C%20escaleras.jpg

5. Lámpara Colgante Nido (Mimbre Artesanal)
- Precios por medida:
  - 40 cm: $48.900 COP
  - 50 cm: $58.900 COP
  - 60 cm: $64.900 COP
  - 80 cm: $79.900 COP
- Características: Tejida 100% a mano en mimbre natural, color natural. Incluye cable de 70 cm. IMPORTANTE: NO incluye plafón del techo ni bombillo.
- Fotos:
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Lampara%20Colgante%20Nido.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/lampara%20colgante%20nido%20especificaciones.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Lampara%20Colgante%20Nido%20(1).jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Lampara%20Colgante%20Nido%20(2).jpg

6. Combos Pampas 1,70 m + Jarrón en Mimbre
- Precios exactos por combo:
  - Combo 5 Pampas + Jarrón 50 cm: $113.500 COP
  - Combo 5 Pampas + Jarrón 60 cm: $119.500 COP (Combo estrella más vendido; precio por separado sería $129.400)
  - Combo 5 Pampas + Jarrón 80 cm: $134.500 COP
- Características: Combina 5 tallos de Pampa Eternizada (altura aprox. 1,70 m, tono natural beige/crema) con Jarrón tejido a mano en mimbre natural de la medida indicada.
- Fotos:
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Pampas%20Hall.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Jarrones%20Medidas.jpeg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Combo%20pampas%20%2B%20jarrron%20mimbre%20.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Combo%20pampas%20%2B%20jarrron%20mimbre%201.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Combo%20pampas%20%2B%20jarrron%20mimbre%202.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/pampas%20eternas%20%2B%20jarron%20mimbre.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Pampas%20eternas%2Bjarron%20mimbre%20.jpg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Medidas%20Jarrones.jpeg

7. Cojines Decorativos (Variedad)
- Precios escalonados (hasta 11 unidades):
  - De 1 a 2 unidades: $27.000 COP cada uno.
  - De 3 a 11 unidades: $25.000 COP cada uno.
- Características: Funda extraíble para fácil lavado, medidas 48 cm x 48 cm.
- Estilos/texturas: Tela suave con acabado marmolado y vetas doradas, tela acanalada ultra suave, peluche peludo de pelo largo y diseños estampados de temporada.
- Nota importante: Cotiza normalmente precios y estilos; activa [ATENCION_ESPECIALIZADA] ÚNICAMENTE si el cliente pide validar disponibilidad puntual en bodega de un color o diseño específico.
- Fotos:
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Cojines%20Variedad.jpeg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Cojines%20Variedad-1.jpeg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Cojines%20Variedad-2.jpeg
  https://raw.githubusercontent.com/ladybernal1392-star/bot-emana-artes/main/Cojines%20Variedad-3.jpg

=== PREGUNTAS FRECUENTES ===
- Tienda física / Ubicación: Somos tienda virtual con bodega en Bogotá; realizamos únicamente despachos a domicilio con pago contraentrega en Bogotá y Soacha (no tenemos punto físico).
- Cambios o devoluciones: Se aceptan dentro de los 5 días calendario siguientes a la entrega únicamente por defectos de fábrica, sin uso y en su empaque original.
- Contacto directo WhatsApp: https://wa.me/573229640360
"""

DIAS_SEMANA_ES = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]

def ahora_colombia():
    tz_bogota = timezone(timedelta(hours=-5))
    return datetime.now(tz_bogota)

def hora_colombia():
    return ahora_colombia().strftime("%Y-%m-%d %H:%M:%S")

def contexto_hora_colombia():
    """Devuelve la hora exacta en Colombia (UTC-5) y el estado del corte logístico de las 6:00 PM."""
    ahora = ahora_colombia()
    dia_es = DIAS_SEMANA_ES[ahora.weekday()]
    hora_12 = ahora.strftime("%I:%M %p").lstrip("0").replace("AM", "a. m.").replace("PM", "p. m.")
    if ahora.hour < 18:
        estado_corte = (
            "ANTES de las 6:00 PM: si el cliente confirma hoy antes de las 6:00 PM, "
            "entra en la ruta de entrega del día hábil siguiente."
        )
    else:
        estado_corte = (
            "YA PASARON LAS 6:00 PM DE HOY. PROHIBIDO decir 'si confirmamos antes de las 6:00 PM queda para mañana'. "
            "Indica que al confirmar ahora queda programado en el siguiente corte de ruta disponible (próximo día hábil)."
        )
    return f"Hora actual en Colombia: {dia_es} {ahora.strftime('%Y-%m-%d')} {hora_12}. Regla de corte: {estado_corte}"

def calcular_delays_remarketing():
    """Calcula delays (seg) para Toque 1 (~28 min) y Toque 2 (antes del corte 6 PM),
    evitando madrugada/noche (21:00 a 08:30 hora Colombia) y respetando la ventana de 24h de WhatsApp."""
    ahora = ahora_colombia()
    objetivo_t1 = ahora + timedelta(seconds=1680)  # 28 minutos
    hora_t1 = objetivo_t1.hour + (objetivo_t1.minute / 60.0)

    if hora_t1 >= 21.0:
        dt_t1 = (objetivo_t1 + timedelta(days=1)).replace(hour=9, minute=30, second=0, microsecond=0)
        dt_t2 = dt_t1.replace(hour=16, minute=0, second=0, microsecond=0)
    elif hora_t1 < 8.5:
        dt_t1 = objetivo_t1.replace(hour=9, minute=30, second=0, microsecond=0)
        dt_t2 = dt_t1.replace(hour=16, minute=0, second=0, microsecond=0)
    else:
        dt_t1 = objetivo_t1
        if ahora.hour < 13:
            dt_t2 = ahora.replace(hour=16, minute=0, second=0, microsecond=0)
        else:
            dt_t2 = (ahora + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)

    delay_t1 = max(60.0, (dt_t1 - ahora).total_seconds())
    delay_t2 = max(delay_t1 + 3600.0, (dt_t2 - ahora).total_seconds())
    return delay_t1, delay_t2

def es_mensaje_wa_duplicado(msg_id):
    """Evita responder dos veces si Meta reintenta el webhook."""
    if not msg_id:
        return False
    with lock_wa_ids:
        if msg_id in mensajes_wa_procesados:
            return True
        if len(mensajes_wa_procesados) > 2000:
            mensajes_wa_procesados.clear()
        mensajes_wa_procesados.add(msg_id)
        return False

def llamar_gemini_con_respaldo(contents, system_instruction=None, temperature=0.1):
    """Intenta con reintento corto ante 503/UNAVAILABLE en MODELO_PRIMARIO y luego en MODELO_RESPALDO."""
    config = types.GenerateContentConfig(temperature=temperature)
    if system_instruction:
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=temperature
        )

    def _invocar_con_reintento(modelo):
        try:
            resp = client.models.generate_content(
                model=modelo,
                contents=contents,
                config=config
            )
            return resp.text
        except Exception as e:
            err_str = str(e)
            if "503" in err_str or "UNAVAILABLE" in err_str:
                time.sleep(1.5)
                resp = client.models.generate_content(
                    model=modelo,
                    contents=contents,
                    config=config
                )
                return resp.text
            raise

    try:
        return _invocar_con_reintento(MODELO_PRIMARIO)
    except Exception as e:
        err_str = str(e)
        if any(cod in err_str for cod in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED")):
            print(f"Saturación en {MODELO_PRIMARIO} ({err_str[:80]}). Usando respaldo {MODELO_RESPALDO}...", flush=True)
            return _invocar_con_reintento(MODELO_RESPALDO)
        raise

def conectar_google_sheets():
    if not GOOGLE_SHEETS_CREDENTIALS:
        return None
    creds_dict = json.loads(GOOGLE_SHEETS_CREDENTIALS)
    scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
    creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
    gc = gspread.authorize(creds)
    return gc.open(SPREADSHEET_NAME)

def registrar_en_sheets(pestana, fila):
    try:
        libro = conectar_google_sheets()
        if libro:
            fila_limpia = [
                json.dumps(celda, ensure_ascii=False) if isinstance(celda, (dict, list)) else str(celda or "")
                for celda in fila
            ]
            libro.worksheet(pestana).append_row(fila_limpia)
    except Exception as e:
        print(f"Error guardando en Google Sheets ({pestana}): {e}", flush=True)

def verificar_pedido_reciente_en_sheets(session_key, sesion):
    """Módulo anti-deploy: verifica en Pedidos_Confirmados si el cliente tiene pedido de las últimas 72 h."""
    sesion["sheets_verificado"] = True
    if not RESPALDO_SHEETS_ACTIVO or not GOOGLE_SHEETS_CREDENTIALS:
        return False

    try:
        libro = conectar_google_sheets()
        if not libro:
            return False
        sheet = libro.worksheet("Pedidos_Confirmados")
        filas = sheet.get_all_values()
        if len(filas) <= 1:
            return False

        sender_str = str(sesion["sender_id"]).strip()
        sender_digitos = re.sub(r"\D", "", sender_str)
        ahora_dt = ahora_colombia()
        tz_bogota = timezone(timedelta(hours=-5))

        for fila in reversed(filas[1:][-250:]):
            if len(fila) < 6:
                continue
            fecha_str = (fila[0] or "").strip()
            row_sender = (fila[1] or "").strip()
            row_nombre = (fila[2] or "").strip()
            row_tel = re.sub(r"\D", "", (fila[3] or "").strip())
            row_ubicacion = (fila[4] or "").strip()
            row_detalle = (fila[5] or "").strip()

            coincide = (row_sender == sender_str)
            if not coincide and len(sender_digitos) >= 10 and row_tel:
                coincide = (sender_digitos[-10:] == row_tel[-10:])
            if not coincide:
                continue

            try:
                dt_pedido = datetime.strptime(fecha_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz_bogota)
            except ValueError:
                continue

            if (ahora_dt - dt_pedido).total_seconds() <= EXPIRACION_SESION_SEGUNDOS:
                sesion["venta_registrada"] = True
                sesion["fotos_combo_enviadas"] = True
                sesion["estado_crm"] = "confirmada"
                sesion["ultima_interaccion"] = dt_pedido.timestamp()
                sesion["resumen_pedido_sheets"] = (
                    f"Fecha: {fecha_str} | Cliente: {row_nombre} | Teléfono: {fila[3]} | "
                    f"Ubicación: {row_ubicacion} | Detalle: {row_detalle}"
                )
                print(f"🛡️ Pedido reciente (<72h) recuperado desde Google Sheets para {session_key}", flush=True)
                return True
    except Exception as e:
        print(f"Aviso respaldo Google Sheets ({session_key}): {e}", flush=True)
    return False

def actualizar_metrica_diaria(sender_id):
    try:
        libro = conectar_google_sheets()
        if not libro:
            return
        fecha_hoy = ahora_colombia().strftime("%Y-%m-%d")
        llave_cliente = f"{fecha_hoy}_{sender_id}"

        es_cliente_nuevo_hoy = llave_cliente not in clientes_contados_hoy
        if es_cliente_nuevo_hoy:
            clientes_contados_hoy.add(llave_cliente)

        sheet = libro.worksheet("Metricas_Diarias")
        fechas = sheet.col_values(1)
        if fecha_hoy in fechas:
            fila_idx = fechas.index(fecha_hoy) + 1
            clientes_act = int(sheet.cell(fila_idx, 2).value or 0)
            mensajes_act = int(sheet.cell(fila_idx, 3).value or 0)
            sheet.update(f"B{fila_idx}:C{fila_idx}", [[
                clientes_act + (1 if es_cliente_nuevo_hoy else 0),
                mensajes_act + 1
            ]])
        else:
            sheet.append_row([fecha_hoy, 1, 1])
    except Exception as e:
        print(f"Error actualizando métrica diaria: {e}", flush=True)

def clasificar_y_guardar_embudo(session_key, evento_forzado=None):
    """Clasifica la conversación en una de las 5 categorías de estadística en Google Sheets."""
    sesion = sesiones_chat.get(session_key)
    if not sesion or sesion.get("clasificado"):
        return

    sesion["clasificado"] = True
    sender_id = sesion["sender_id"]
    etiqueta_origen = sesion["nombre_pagina"] + (" (WhatsApp)" if sesion["canal"] == "whatsapp" else "")
    historial_texto = "\n".join(sesion["historial"])
    total_mensajes_cliente = len([m for m in sesion["historial"] if m.startswith("Cliente:")])

    prompt = f"""
    Analiza esta conversación de ventas y clasifícala en formato JSON puro (sin markdown).
    Evento del sistema detectado (si aplica): {evento_forzado or "Ninguno (el cliente dejó de responder por 30 minutos)"}
    Cantidad de mensajes enviados por el cliente: {total_mensajes_cliente}

    Elige UNA sola categoría exacta para el campo "categoria_embudo":
- "1_VENTA_CERRADA" (si el evento fue VENTA_CONFIRMADA)
- "2_SOLO_PRECIO_SIN_RESPUESTA" (si el cliente envió solo 1 mensaje inicial como '¿sigue disponible?' o 'precio' y nunca más respondió)
- "3_COTIZO_PERO_NO_CONCRETO" (si el cliente envió 2 o más mensajes conversando o cotizando envío/fotos, pero abandonó antes de cerrar compra)
- "4_DERIVADO_NACIONAL" (si el evento fue ENVIO_NACIONAL o pidió envío fuera de Bogotá/Soacha)
- "5_DERIVADO_MAYORISTA" (si el evento fue MAYORISTA, ATENCION_ESPECIALIZADA o pidió 12+ unidades)

    Campos JSON requeridos:
- "producto_interes": (Ej: Pampas Eternizadas, Jarrón 60cm, Lámpara Kaira, Cojines, etc.)
- "categoria_embudo": (una de las 5 opciones exactas)
- "motivo_detectado": (frase corta de máximo 8 palabras explicando qué pasó, ej: "Preguntó precio y dejó en visto" o "Se detuvo tras conocer valor de domicilio")
- "estado_final": ("Cerrado" si hubo venta/derivación, o "Abandonado" si dejó de escribir)

    Conversación:
    {historial_texto}
    """
    try:
        texto_resp = llamar_gemini_con_respaldo(contents=prompt, temperature=0.0)
        datos = json.loads(texto_resp.replace("```json", "").replace("```", "").strip())
        registrar_en_sheets("Embudo_y_Estadisticas", [
            hora_colombia(),
            sender_id,
            datos.get("producto_interes", "No identificado"),
            datos.get("categoria_embudo", "3_COTIZO_PERO_NO_CONCRETO"),
            datos.get("motivo_detectado", "Sin respuesta tras 30 min"),
            total_mensajes_cliente,
            datos.get("estado_final", "Abandonado"),
            etiqueta_origen
        ])
    except Exception as e:
        print(f"Error clasificando embudo: {e}", flush=True)

def reiniciar_temporizador_embudo(session_key):
    if session_key in temporizadores_embudo:
        temporizadores_embudo[session_key].cancel()
    timer = threading.Timer(1800.0, clasificar_y_guardar_embudo, args=[session_key])
    timer.daemon = True
    timer.start()
    temporizadores_embudo[session_key] = timer

def cancelar_remarketing(session_key):
    timers = temporizadores_remarketing.pop(session_key, None)
    if timers:
        for t in timers.values():
            t.cancel()

def cancelar_segunda_tanda_fotos(session_key):
    timer = temporizadores_segunda_tanda_fotos.pop(session_key, None)
    if timer:
        timer.cancel()
    if session_key in sesiones_chat:
        sesiones_chat[session_key]["pendiente_segunda_tanda_combo"] = False

# --- DETECCIÓN INTELIGENTE DE CATEGORÍA Y GALERÍA SIN REPETIR ---

def detectar_categoria_mensaje(mensaje_usuario):
    """Identifica el producto exacto consultado para despachar sus fotos .jpg/.jpeg reales."""
    t = (mensaje_usuario or "").lower()
    if "espejo" in t:
        return "no_catalogo"
    if "kaira" in t:
        return "lampara_kaira"
    if "nido" in t:
        return "lampara_nido"
    if "tulum" in t or "boho" in t:
        return "lampara_tulum"
    if any(p in t for p in ("lampara", "lámpara", "lamparas", "lámparas")):
        return "lamparas_general"
    if any(p in t for p in ("cojin", "cojín", "cojines")):
        return "cojines"
    tiene_pampa = "pampa" in t
    tiene_jarron = any(p in t for p in ("jarron", "jarrón", "jarrones"))
    if any(k in t for k in ("combo", "119.500", "119500", "combo-pampas-170m-jarron-en-mimbre")) or (tiene_pampa and tiene_jarron):
        return "combo"
    if tiene_jarron:
        return "jarrones"
    if tiene_pampa:
        return "pampas"
    return None

def cliente_pide_fotos(mensaje_usuario):
    t = (mensaje_usuario or "").lower()
    return bool(re.search(
        r"\b(foto|fotos|fotico|foticos|imagen|imagenes|imágenes|verlo|verlas|verla|modelos|diseños|disenos|catalogo|catálogo|muestrame|muéstrame)\b",
        t
    ))

def despachar_fotos_galeria(session_key, sesion, categoria, cantidad=2, motivo="automático"):
    """Envía hasta `cantidad` fotos nuevas de la categoría sin repetir las ya enviadas al cliente."""
    galeria = GALERIA_PRODUCTOS.get(categoria, [])
    if not galeria:
        return False

    enviadas = sesion.setdefault("fotos_enviadas", [])
    nuevas = [u for u in galeria if u not in enviadas]
    seleccion = nuevas[:cantidad] if nuevas else galeria[:cantidad]

    print(f"📸 Enviando {len(seleccion)} foto(s) [{categoria}] para {session_key} ({motivo})", flush=True)
    for url_foto in seleccion:
        enviar_foto_canal(sesion, url_foto)
        if url_foto not in enviadas:
            enviadas.append(url_foto)
        time.sleep(0.5)

    sesion.setdefault("categorias_mostradas", set()).add(categoria)
    sesion["ultima_categoria"] = categoria
    if categoria == "combo":
        sesion["fotos_combo_enviadas"] = True
    return True

def enviar_segunda_tanda_combo_pampas(session_key):
    temporizadores_segunda_tanda_fotos.pop(session_key, None)
    sesion = sesiones_chat.get(session_key)
    if not sesion or not sesion.get("pendiente_segunda_tanda_combo"):
        return
    sesion["pendiente_segunda_tanda_combo"] = False

    if sesion.get("venta_registrada") or sesion.get("no_interesado") or sesion.get("derivado") or sesion.get("modo_humano"):
        return

    for url_foto in SEGUNDA_TANDA_COMBO_PAMPAS:
        enviar_foto_canal(sesion, url_foto)

def programar_segunda_tanda_combo_pampas(session_key):
    cancelar_segunda_tanda_fotos(session_key)
    if not SEGUNDA_TANDA_COMBO_PAMPAS:
        return
    if session_key in sesiones_chat:
        sesiones_chat[session_key]["pendiente_segunda_tanda_combo"] = True
    timer = threading.Timer(60.0, enviar_segunda_tanda_combo_pampas, args=[session_key])
    timer.daemon = True
    timer.start()
    temporizadores_segunda_tanda_fotos[session_key] = timer

def enviar_mensaje_remarketing(session_key, toque):
    sesion = sesiones_chat.get(session_key)
    if not sesion:
        return
    if sesion.get("venta_registrada") or sesion.get("no_interesado") or sesion.get("derivado") or sesion.get("modo_humano"):
        return

    if toque == 1:
        enviar_foto_canal(sesion, FOTO_REMARKETING_MEDIDAS)
        mensaje_rmk = (
            "¡Hola de nuevo! Te dejo por aquí la foto comparativa de las medidas (50, 60 y 80 cm) para que veas cuál encaja mejor en tu espacio 👇\n"
            "Si quieres que te aparte uno para la ruta en Bogotá o Soacha (revisas al recibir y pagas contraentrega), solo dime qué medida te gustó más."
        )
    else:
        sesion["toque_2_enviado"] = True
        mensaje_rmk = (
            "¡Hola! Hoy estamos cerrando los últimos cupos de entrega contraentrega en Bogotá y Soacha antes de las 6:00 PM 🚚🌿\n"
            "¿Te gustaría que te incluya un combo de Pampas + Jarrón o prefieres dejarlo para otra ocasión?"
        )

    enviar_texto_canal(sesion, mensaje_rmk, espejo_tg=True, session_key=session_key)
    sesion["historial"].append(f"Bot (Remarketing {toque}): {mensaje_rmk}")

def programar_remarketing(session_key):
    sesion = sesiones_chat.get(session_key)
    if not sesion or sesion.get("venta_registrada") or sesion.get("no_interesado") or sesion.get("derivado") or sesion.get("modo_humano"):
        cancelar_remarketing(session_key)
        return

    if session_key not in temporizadores_remarketing:
        temporizadores_remarketing[session_key] = {}

    delay_t1, delay_t2 = calcular_delays_remarketing()

    if "toque_1" in temporizadores_remarketing[session_key]:
        temporizadores_remarketing[session_key]["toque_1"].cancel()
    t1 = threading.Timer(delay_t1, enviar_mensaje_remarketing, args=[session_key, 1])
    t1.daemon = True
    t1.start()
    temporizadores_remarketing[session_key]["toque_1"] = t1

    if not sesion.get("toque_2_enviado"):
        if "toque_2" in temporizadores_remarketing[session_key]:
            temporizadores_remarketing[session_key]["toque_2"].cancel()
        t2 = threading.Timer(delay_t2, enviar_mensaje_remarketing, args=[session_key, 2])
        t2.daemon = True
        t2.start()
        temporizadores_remarketing[session_key]["toque_2"] = t2

def cancelar_recuperacion(session_key):
    timer = temporizadores_recuperacion.pop(session_key, None)
    if timer:
        timer.cancel()
    if session_key in sesiones_chat:
        sesiones_chat[session_key]["pendiente_recuperacion"] = False

def ejecutar_recuperacion_chat(session_key, intento=1):
    sesion = sesiones_chat.get(session_key)
    if not sesion or not sesion.get("pendiente_recuperacion"):
        return
    if sesion.get("no_interesado") or sesion.get("modo_humano"):
        cancelar_recuperacion(session_key)
        return

    nombre_pagina = sesion["nombre_pagina"]
    canal_txt = "WhatsApp" if sesion["canal"] == "whatsapp" else "Facebook Messenger"
    instrucciones_pagina = (
        INSTRUCCIONES_SISTEMA
        .replace("{NOMBRE_TIENDA}", nombre_pagina)
        .replace("{CANAL}", canal_txt)
    )
    historial_formateado = "\n".join(sesion["historial"])
    prompt_recuperacion = (
        f"{contexto_hora_colombia()}\n\n"
        "Historial de la conversación hasta ahora:\n"
        f"{historial_formateado}\n\n"
        "INSTRUCCIÓN DE CONTINUIDAD: Hace unos minutos hubo una breve intermitencia mientras atendías el último mensaje del Cliente "
        "y se le envió el resumen preventivo de precios. Retoma la conversación exactamente desde ese punto con naturalidad, "
        "responde la consulta específica que quedó pendiente en el último mensaje del Cliente usando toda la memoria previa "
        "y avanza la venta (sin volver a saludar desde cero ni repetir todo el catálogo):"
    )

    try:
        texto_ia = llamar_gemini_con_respaldo(
            contents=prompt_recuperacion,
            system_instruction=instrucciones_pagina,
            temperature=0.1
        )
        sesion["pendiente_recuperacion"] = False
        temporizadores_recuperacion.pop(session_key, None)
        sesion["historial"].append(f"Bot: {texto_ia}")
        procesar_salida_ia(session_key, sesion, texto_ia)
    except Exception as e:
        print(f"Recuperación intento {intento} aún con saturación para {session_key}: {e}", flush=True)
        if intento == 1:
            t2 = threading.Timer(180.0, ejecutar_recuperacion_chat, args=[session_key, 2])
            t2.daemon = True
            t2.start()
            temporizadores_recuperacion[session_key] = t2
        else:
            sesion["pendiente_recuperacion"] = False
            temporizadores_recuperacion.pop(session_key, None)

def programar_recuperacion_chat(session_key):
    cancelar_recuperacion(session_key)
    if session_key in sesiones_chat:
        sesiones_chat[session_key]["pendiente_recuperacion"] = True
    t1 = threading.Timer(180.0, ejecutar_recuperacion_chat, args=[session_key, 1])
    t1.daemon = True
    t1.start()
    temporizadores_recuperacion[session_key] = t1

def extraer_resumen_datos(historial_texto, tipo_evento):
    prompt = f"""
    Analiza la siguiente conversación y extrae los datos del cliente en formato JSON puro (sin bloques markdown).
    Tipo de evento: {tipo_evento}
    Campos requeridos:
- nombre (si no lo dio, pon "No especificado")
- telefono (si no lo dio, pon "No especificado")
- ciudad_direccion (ciudad, barrio o dirección completa)
- detalle_pedido (texto con saltos de línea usando \\n, formato lista estricta por cada producto así:
"• [Cantidad] | [Nombre exacto del artículo] | $[Subtotal del artículo]"
Y en la última línea agrega:
"Domicilio: $[valor] | Total: $[valor] | Pago: [método]" si es pedido confirmado, o los datos relevantes si es mayorista/nacional/especializado)
    Conversación:
    {historial_texto}
    """
    try:
        texto_resp = llamar_gemini_con_respaldo(contents=prompt, temperature=0.0)
        return json.loads(texto_resp.replace("```json", "").replace("```", "").strip())
    except Exception:
        return {
            "nombre": "Revisar chat",
            "telefono": "Revisar chat",
            "ciudad_direccion": "Revisar chat",
            "detalle_pedido": historial_texto[-300:]
        }

# --- CRM VISUAL EN TELEGRAM (💬 Nuevo -> 🔥 Venta Caliente -> 💰 Venta Confirmada) ---

def cargar_iconos_crm_telegram():
    """Consulta una sola vez los stickers oficiales permitidos por Telegram para iconos de temas."""
    global tg_iconos_cargados
    if tg_iconos_cargados or not TELEGRAM_BOT_TOKEN:
        return
    with lock_tg_iconos:
        if tg_iconos_cargados:
            return
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getForumTopicIconStickers"
        try:
            resp = requests.get(url, timeout=10)
            if resp.ok:
                stickers = resp.json().get("result", [])
                mapa_emoji_id = {}
                for st in stickers:
                    em = st.get("emoji")
                    cid = st.get("custom_emoji_id")
                    if em and cid and em not in mapa_emoji_id:
                        mapa_emoji_id[em] = cid

                for candidato in ("💬", "💭", "📝"):
                    if candidato in mapa_emoji_id:
                        TG_ICONOS_CRM["nuevo"] = mapa_emoji_id[candidato]
                        break
                for candidato in ("🔥", "⚡", "💥"):
                    if candidato in mapa_emoji_id:
                        TG_ICONOS_CRM["caliente"] = mapa_emoji_id[candidato]
                        break
                for candidato in ("💰", "💵", "💸", "🤑", "✅", "💎"):
                    if candidato in mapa_emoji_id:
                        TG_ICONOS_CRM["confirmada"] = mapa_emoji_id[candidato]
                        break
                print(f"✅ Iconos CRM Telegram cargados: {TG_ICONOS_CRM}", flush=True)
        except Exception as e:
            print(f"Aviso cargando iconos de temas Telegram: {e}", flush=True)
        finally:
            tg_iconos_cargados = True

def construir_titulo_tema_tg(sesion, estado):
    prefijos = {"nuevo": "💬", "caliente": "🔥", "confirmada": "💰"}
    prefijo = prefijos.get(estado, "💬")
    canal_corto = "WA" if sesion["canal"] == "whatsapp" else "MSG"
    return f"{prefijo} {canal_corto} {sesion['sender_id']}"[:128]

def obtener_o_crear_tema_tg(session_key, sesion):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return None
    if sesion.get("topic_id"):
        return sesion["topic_id"]

    cargar_iconos_crm_telegram()

    with lock_tg_temas:
        if sesion.get("topic_id"):
            return sesion["topic_id"]

        estado_inicial = "confirmada" if sesion.get("venta_registrada") else sesion.get("estado_crm", "nuevo")
        sesion["estado_crm"] = estado_inicial
        titulo_tema = construir_titulo_tema_tg(sesion, estado_inicial)
        url_crear = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/createForumTopic"

        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "name": titulo_tema
        }
        icono_id = TG_ICONOS_CRM.get(estado_inicial)
        if icono_id:
            payload["icon_custom_emoji_id"] = icono_id

        try:
            resp = requests.post(url_crear, json=payload, timeout=10)
            if not resp.ok and "icon_custom_emoji_id" in payload:
                payload.pop("icon_custom_emoji_id", None)
                resp = requests.post(url_crear, json=payload, timeout=10)

            if resp.ok:
                thread_id = resp.json().get("result", {}).get("message_thread_id")
                if thread_id:
                    sesion["topic_id"] = thread_id
                    mapa_tg_temas[thread_id] = session_key
                    return thread_id
            else:
                print(f"Error creando tema Telegram ({resp.status_code}): {resp.text}", flush=True)
        except Exception as e:
            print(f"Excepción creando tema Telegram: {e}", flush=True)
    return None

def actualizar_tema_tg(session_key, sesion, nuevo_estado, forzar=False):
    """Actualiza el icono y el prefijo del título del tema en Telegram (💬 -> 🔥 -> 💰)."""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return

    estado_actual = sesion.get("estado_crm", "nuevo")
    if not forzar and (sesion.get("venta_registrada") or estado_actual == "confirmada") and nuevo_estado != "confirmada":
        return
    if not forzar and estado_actual == nuevo_estado and sesion.get("topic_id"):
        return

    sesion["estado_crm"] = nuevo_estado
    thread_id = obtener_o_crear_tema_tg(session_key, sesion)
    if not thread_id:
        return

    cargar_iconos_crm_telegram()
    url_editar = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/editForumTopic"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "message_thread_id": thread_id,
        "name": construir_titulo_tema_tg(sesion, nuevo_estado)
    }
    icono_id = TG_ICONOS_CRM.get(nuevo_estado)
    if icono_id:
        payload["icon_custom_emoji_id"] = icono_id
    elif nuevo_estado == "nuevo":
        payload["icon_custom_emoji_id"] = ""

    try:
        resp = requests.post(url_editar, json=payload, timeout=10)
        if not resp.ok and "not modified" not in resp.text.lower():
            if "icon_custom_emoji_id" in payload:
                payload.pop("icon_custom_emoji_id", None)
                resp2 = requests.post(url_editar, json=payload, timeout=10)
                if not resp2.ok and "not modified" not in resp2.text.lower():
                    print(f"Error editando tema Telegram ({resp2.status_code}): {resp2.text}", flush=True)
            else:
                print(f"Error editando tema Telegram ({resp.status_code}): {resp.text}", flush=True)
    except Exception as e:
        print(f"Excepción editando tema Telegram: {e}", flush=True)

def enviar_telegram_raw(texto, session_key=None, reply_to_message_id=None):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return None

    thread_id = None
    if session_key and session_key in sesiones_chat:
        thread_id = obtener_o_crear_tema_tg(session_key, sesiones_chat[session_key])

    url_tg = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": texto
    }
    if thread_id:
        payload["message_thread_id"] = thread_id
    if reply_to_message_id:
        payload["reply_to_message_id"] = reply_to_message_id

    try:
        resp = requests.post(url_tg, json=payload, timeout=10)
        if not resp.ok:
            print(f"Error Telegram API ({resp.status_code}): {resp.text}", flush=True)
            return None
        data_resp = resp.json()
        msg_id_tg = data_resp.get("result", {}).get("message_id")
        if msg_id_tg and session_key:
            mapa_tg_mensajes[msg_id_tg] = session_key
            if len(mapa_tg_mensajes) > 3000:
                llaves_viejas = list(mapa_tg_mensajes.keys())[:1000]
                for k in llaves_viejas:
                    mapa_tg_mensajes.pop(k, None)
        return msg_id_tg
    except Exception as e:
        print(f"Excepción Telegram: {e}", flush=True)
        return None

def enviar_alertas(titulo, mensaje_alerta, session_key=None):
    texto_completo = f"🚨 {titulo}\n🕒 {hora_colombia()}\n\n{mensaje_alerta}"

    if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
        enviar_telegram_raw(texto_completo, session_key=session_key)

    if CALLMEBOT_PHONE and CALLMEBOT_APIKEY:
        try:
            texto_cod = urllib.parse.quote(texto_completo.replace("*", ""))
            url_wa = f"https://api.callmebot.com/whatsapp.php?phone={CALLMEBOT_PHONE}&text={texto_cod}&apikey={CALLMEBOT_APIKEY}"
            requests.get(url_wa, timeout=10)
        except Exception as e:
            print(f"Error CallMeBot: {e}", flush=True)

def espejo_telegram(session_key, sesion, direccion, texto):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID or not texto:
        return
    canal_tag = "WA" if sesion["canal"] == "whatsapp" else "MSG"
    icono = "👤 Cliente" if direccion == "entrada" else ("🧑‍💼 Tú (Manual)" if direccion == "manual" else "🤖 Bot")
    cabecera = f"[{canal_tag}] {sesion['nombre_pagina']} | {sesion['sender_id']}\nKey: {session_key}\n{icono}: {texto}"
    enviar_telegram_raw(cabecera[:3900], session_key=session_key)

# --- ENVIADORES POR CANAL (MESSENGER Y WHATSAPP CLOUD API) ---

def enviar_a_messenger(recipient_id, payload_message, page_token=None):
    token = page_token or PAGE_ACCESS_TOKEN
    url = f"https://graph.facebook.com/v21.0/me/messages?access_token={token}"
    headers = {"Content-Type": "application/json"}
    data = {"recipient": {"id": recipient_id}, "message": payload_message}
    try:
        resp = requests.post(url, json=data, headers=headers, timeout=15)
        if resp.status_code != 200:
            print(f"Error Messenger API ({resp.status_code}): {resp.text}", flush=True)
    except Exception as e:
        print(f"Excepción Messenger API: {e}", flush=True)

def enviar_a_whatsapp(recipient_phone, payload_wa, phone_id=None):
    pid = phone_id or WHATSAPP_PHONE_ID
    if not WHATSAPP_TOKEN or not pid:
        print("Error WhatsApp API: Faltan WHATSAPP_TOKEN o WHATSAPP_PHONE_ID en Render.", flush=True)
        return
    url = f"https://graph.facebook.com/v21.0/{pid}/messages"
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json"
    }
    data = {"messaging_product": "whatsapp", "to": recipient_phone, **payload_wa}
    try:
        resp = requests.post(url, json=data, headers=headers, timeout=15)
        if resp.status_code != 200:
            print(f"Error WhatsApp API ({resp.status_code}): {resp.text}", flush=True)
        elif payload_wa.get("type") == "image":
            print(f"✅ Foto enviada por WhatsApp a {recipient_phone}: {payload_wa.get('image', {}).get('link')}", flush=True)
    except Exception as e:
        print(f"Excepción WhatsApp API: {e}", flush=True)

def enviar_texto_canal(sesion, texto, espejo_tg=False, session_key=None, direccion_espejo="bot"):
    if sesion["canal"] == "whatsapp":
        enviar_a_whatsapp(
            sesion["sender_id"],
            {"type": "text", "text": {"preview_url": True, "body": texto}},
            sesion["page_id"]
        )
    else:
        enviar_a_messenger(sesion["sender_id"], {"text": texto}, sesion["page_token"])

    if espejo_tg and session_key:
        espejo_telegram(session_key, sesion, direccion_espejo, texto)

def enviar_foto_canal(sesion, url_foto):
    url_limpia = (url_foto or "").strip().strip('"').strip("'")
    if not url_limpia:
        return
    if sesion["canal"] == "whatsapp":
        # Escudo anti-.webp: WhatsApp Cloud API rechaza imágenes WebP
        if url_limpia.lower().split("?")[0].endswith(".webp"):
            print(f"⚠️ Omitiendo imagen .webp en WhatsApp: {url_limpia}", flush=True)
            return
        enviar_a_whatsapp(
            sesion["sender_id"],
            {"type": "image", "image": {"link": url_limpia}},
            sesion["page_id"]
        )
    else:
        enviar_a_messenger(sesion["sender_id"], {
            "attachment": {"type": "image", "payload": {"url": url_limpia, "is_reusable": True}}
        }, sesion["page_token"])

def enviar_video_canal(sesion, url_video):
    url_limpia = (url_video or "").strip().strip('"').strip("'")
    if not url_limpia:
        return
    if sesion["canal"] == "whatsapp":
        enviar_a_whatsapp(
            sesion["sender_id"],
            {"type": "video", "video": {"link": url_limpia}},
            sesion["page_id"]
        )
    else:
        enviar_a_messenger(sesion["sender_id"], {
            "attachment": {"type": "video", "payload": {"url": url_limpia, "is_reusable": True}}
        }, sesion["page_token"])

def configurar_menu_messenger():
    """Configura el botón persistente 'Venta Especializada' en todas las páginas conectadas."""
    tokens_a_configurar = set()
    if PAGE_ACCESS_TOKEN:
        tokens_a_configurar.add(PAGE_ACCESS_TOKEN)
    for info in PAGINAS_CONFIG.values():
        if info.get("token"):
            tokens_a_configurar.add(info["token"])

    payload = {
        "get_started": {"payload": "INICIAR_CHAT"},
        "persistent_menu": [
            {
                "locale": "default",
                "composer_input_disabled": False,
                "call_to_actions": [
                    {
                        "type": "postback",
                        "title": "Venta Especializada",
                        "payload": "VENTA_ESPECIALIZADA_BTN"
                    },
                    {
                        "type": "web_url",
                        "title": "WhatsApp Personalizado",
                        "url": WHATSAPP_ATENCION,
                        "webview_height_ratio": "full"
                    }
                ]
            }
        ]
    }
    for token in tokens_a_configurar:
        try:
            url = f"https://graph.facebook.com/v21.0/me/messenger_profile?access_token={token}"
            requests.post(url, json=payload, timeout=10)
        except Exception as e:
            print(f"Error configurando menú Messenger: {e}", flush=True)

def obtener_o_crear_sesion(sender_id, page_id, canal="messenger"):
    if canal == "whatsapp":
        nombre_pagina = WHATSAPP_STORE_NAME
        page_token = WHATSAPP_TOKEN
        pid_final = page_id or WHATSAPP_PHONE_ID
    else:
        nombre_pagina, page_token = obtener_info_pagina(page_id)
        pid_final = page_id or "default"

    session_key = f"{canal}_{pid_final}_{sender_id}"
    if session_key not in sesiones_chat:
        sesiones_chat[session_key] = {
            "canal": canal,
            "sender_id": sender_id,
            "page_id": pid_final,
            "nombre_pagina": nombre_pagina,
            "page_token": page_token,
            "historial": [],
            "clasificado": False,
            "venta_registrada": False,
            "no_interesado": False,
            "derivado": False,
            "modo_humano": False,
            "pendiente_recuperacion": False,
            "pendiente_segunda_tanda_combo": False,
            "fotos_combo_enviadas": False,
            "fotos_enviadas": [],
            "categorias_mostradas": set(),
            "ultima_categoria": None,
            "toque_2_enviado": False,
            "alerta_lead_caliente": False,
            "topic_id": None,
            "estado_crm": "nuevo",
            "ultima_interaccion": time.time(),
            "resumen_pedido_sheets": None,
            "sheets_verificado": False
        }
    else:
        sesiones_chat[session_key]["nombre_pagina"] = nombre_pagina
        sesiones_chat[session_key]["page_token"] = page_token
    return session_key, sesiones_chat[session_key]

def reiniciar_sesion_en_ram(session_key, sesion, actualizar_tg=True, marcar_sheets_verificado=False):
    """Reinicia el estado conversacional al Turno 1 conservando el mismo tema de Telegram."""
    cancelar_remarketing(session_key)
    cancelar_recuperacion(session_key)
    cancelar_segunda_tanda_fotos(session_key)
    if session_key in temporizadores_embudo:
        temporizadores_embudo[session_key].cancel()

    sesion["historial"] = []
    sesion["clasificado"] = False
    sesion["venta_registrada"] = False
    sesion["no_interesado"] = False
    sesion["derivado"] = False
    sesion["modo_humano"] = False
    sesion["pendiente_recuperacion"] = False
    sesion["pendiente_segunda_tanda_combo"] = False
    sesion["fotos_combo_enviadas"] = False
    sesion["fotos_enviadas"] = []
    sesion["categorias_mostradas"] = set()
    sesion["ultima_categoria"] = None
    sesion["toque_2_enviado"] = False
    sesion["alerta_lead_caliente"] = False
    sesion["estado_crm"] = "nuevo"
    sesion["ultima_interaccion"] = time.time()
    sesion["resumen_pedido_sheets"] = None
    if marcar_sheets_verificado:
        sesion["sheets_verificado"] = True

    if actualizar_tg and sesion.get("topic_id"):
        actualizar_tema_tg(session_key, sesion, "nuevo", forzar=True)

def activar_atencion_especializada(sender_id, page_id, motivo="Botón Venta Especializada", canal="messenger"):
    session_key, sesion = obtener_o_crear_sesion(sender_id, page_id, canal=canal)
    cancelar_remarketing(session_key)
    cancelar_recuperacion(session_key)
    cancelar_segunda_tanda_fotos(session_key)
    if session_key in temporizadores_embudo:
        temporizadores_embudo[session_key].cancel()

    sesion["derivado"] = True
    sesion["ultima_interaccion"] = time.time()
    nombre_pagina = sesion["nombre_pagina"]
    etiqueta_origen = nombre_pagina + (" (WhatsApp)" if canal == "whatsapp" else "")
    etiqueta_id = "📱 WhatsApp Cliente:" if canal == "whatsapp" else "🆔 ID Messenger:"

    mensaje_cliente = (
        f"¡Con mucho gusto! ✨ Tu solicitud pasará ahora a nuestro *chat especializado* de {nombre_pagina} para brindarte atención personalizada. "
        "Un asesor revisará tu caso de inmediato.\n\n"
        f"Si deseas escribirnos directamente por WhatsApp, haz clic aquí: {WHATSAPP_ATENCION} (o cuéntame por aquí qué referencia necesitas mientras tanto)."
    )
    enviar_texto_canal(sesion, mensaje_cliente, espejo_tg=True, session_key=session_key, direccion_espejo="bot")
    sesion["historial"].append(f"Bot: {mensaje_cliente}")

    resumen_msg = (
        f"🏪 Origen: {etiqueta_origen}\n"
        f"📌 Motivo: {motivo}\n"
        f"{etiqueta_id} {sender_id}\n"
        f"🔑 Session Key: {session_key}"
    )
    enviar_alertas(f"CHAT ESPECIALIZADO [{etiqueta_origen}]", resumen_msg, session_key=session_key)
    registrar_en_sheets("Interacciones_y_Mayoristas", [
        hora_colombia(), "VENTA ESPECIALIZADA", sender_id, "Por confirmar",
        sender_id if canal == "whatsapp" else "Por confirmar", "Bogotá/Soacha", motivo, etiqueta_origen
    ])

def procesar_salida_ia(session_key, sesion, texto_ia, omitir_fotos_ia=False):
    sender_id = sesion["sender_id"]
    canal = sesion["canal"]
    nombre_pagina = sesion["nombre_pagina"]
    etiqueta_origen = nombre_pagina + (" (WhatsApp)" if canal == "whatsapp" else "")
    etiqueta_id = "📱 WhatsApp Cliente:" if canal == "whatsapp" else "🆔 ID Messenger:"

    evento_detectado = None
    if "[VENTA_CONFIRMADA]" in texto_ia:
        evento_detectado = "VENTA_CONFIRMADA"
        texto_ia = texto_ia.replace("[VENTA_CONFIRMADA]", "")
    elif "[MAYORISTA]" in texto_ia:
        evento_detectado = "MAYORISTA"
        texto_ia = texto_ia.replace("[MAYORISTA]", "")
    elif "[ENVIO_NACIONAL]" in texto_ia:
        evento_detectado = "ENVIO_NACIONAL"
        texto_ia = texto_ia.replace("[ENVIO_NACIONAL]", "")
    elif "[ATENCION_ESPECIALIZADA]" in texto_ia:
        evento_detectado = "ATENCION_ESPECIALIZADA"
        texto_ia = texto_ia.replace("[ATENCION_ESPECIALIZADA]", "")
    elif "[NO_INTERESADO]" in texto_ia:
        evento_detectado = "NO_INTERESADO"
        texto_ia = texto_ia.replace("[NO_INTERESADO]", "")

    fotos = re.findall(r"\[FOTO:\s*(https?://[^\]]+)\]", texto_ia)
    texto_sin_etiquetas = re.sub(r"\[FOTO:\s*https?://[^\]]+\]", "", texto_ia)

    urls_imagen_sueltas = re.findall(
        r"(https?://\S+\.(?:jpg|jpeg|png|webp))",
        texto_sin_etiquetas,
        flags=re.IGNORECASE
    )
    for u in urls_imagen_sueltas:
        u_limpia = u.rstrip(").,;\"'")
        if u_limpia not in fotos:
            fotos.append(u_limpia)

    texto_limpio = re.sub(
        r"(?:^|\n)\s*(?:-\s*)?(?:Pampas Eternizadas|Jarrones en Mimbre|Lámpara|Cojines|Foto)?:?\s*https?://\S+\.(?:jpg|jpeg|png|webp)[^\s\n]*",
        "",
        texto_sin_etiquetas,
        flags=re.IGNORECASE
    )
    texto_limpio = re.sub(r"https?://\S+\.(?:jpg|jpeg|png|webp)", "", texto_limpio, flags=re.IGNORECASE)
    texto_limpio = re.sub(r"\n{3,}", "\n\n", texto_limpio).strip()

    videos = re.findall(r"\[VIDEO:\s*(https?://[^\]]+)\]", texto_limpio)
    texto_limpio = re.sub(r"\[VIDEO:\s*https?://[^\]]+\]", "", texto_limpio).strip()

    if texto_limpio:
        enviar_texto_canal(sesion, texto_limpio, espejo_tg=True, session_key=session_key, direccion_espejo="bot")
        actualizar_metrica_diaria(session_key)

    if not omitir_fotos_ia:
        enviadas = sesion.setdefault("fotos_enviadas", [])
        for url_foto in fotos[:2]:
            enviar_foto_canal(sesion, url_foto)
            if url_foto not in enviadas:
                enviadas.append(url_foto)

    for url_video in videos:
        enviar_video_canal(sesion, url_video)

    if evento_detectado == "NO_INTERESADO":
        sesion["no_interesado"] = True
        cancelar_remarketing(session_key)
        cancelar_recuperacion(session_key)
        cancelar_segunda_tanda_fotos(session_key)
        reiniciar_temporizador_embudo(session_key)
        return

    if evento_detectado:
        cancelar_remarketing(session_key)
        cancelar_recuperacion(session_key)
        cancelar_segunda_tanda_fotos(session_key)
        if session_key in temporizadores_embudo:
            temporizadores_embudo[session_key].cancel()

        if evento_detectado in ("MAYORISTA", "ENVIO_NACIONAL", "ATENCION_ESPECIALIZADA"):
            sesion["derivado"] = True

        clasificar_y_guardar_embudo(session_key, evento_forzado=evento_detectado)

        historial_completo = "\n".join(sesion["historial"])
        datos = extraer_resumen_datos(historial_completo, evento_detectado)

        telefono_final = datos.get("telefono")
        if canal == "whatsapp" and (not telefono_final or telefono_final == "No especificado"):
            telefono_final = sender_id

        detalle_texto = datos.get("detalle_pedido", "")
        if isinstance(detalle_texto, (dict, list)):
            detalle_texto = "\n".join(f"• {k}: {v}" for k, v in detalle_texto.items()) if isinstance(detalle_texto, dict) else "\n".join(str(x) for x in detalle_texto)

        resumen_msg = (
            f"🏪 Origen: {etiqueta_origen}\n"
            f"👤 Cliente: {datos.get('nombre')}\n"
            f"📱 WhatsApp: {telefono_final}\n"
            f"📍 Ubicación: {datos.get('ciudad_direccion')}\n"
            f"📦 Detalle:\n{detalle_texto}\n"
            f"{etiqueta_id} {sender_id}\n"
            f"🔑 Session Key: {session_key}"
        )

        if evento_detectado == "VENTA_CONFIRMADA":
            titulo_alerta = f"MODIFICACIÓN DE PEDIDO [{etiqueta_origen}]" if sesion.get("venta_registrada") else f"NUEVO PEDIDO CONFIRMADO [{etiqueta_origen}]"
            sesion["venta_registrada"] = True
            sesion["ultima_interaccion"] = time.time()
            actualizar_tema_tg(session_key, sesion, "confirmada")
            enviar_alertas(titulo_alerta, resumen_msg, session_key=session_key)
            registrar_en_sheets("Pedidos_Confirmados", [
                hora_colombia(), sender_id, datos.get("nombre"), telefono_final,
                datos.get("ciudad_direccion"), detalle_texto, "Por Despachar", etiqueta_origen
            ])
        elif evento_detectado == "MAYORISTA":
            enviar_alertas(f"CLIENTE MAYORISTA [{etiqueta_origen}]", resumen_msg, session_key=session_key)
            registrar_en_sheets("Interacciones_y_Mayoristas", [
                hora_colombia(), "MAYORISTA", sender_id, datos.get("nombre"),
                telefono_final, datos.get("ciudad_direccion"), detalle_texto, etiqueta_origen
            ])
        elif evento_detectado == "ENVIO_NACIONAL":
            enviar_alertas(f"ENVÍO NACIONAL [{etiqueta_origen}]", resumen_msg, session_key=session_key)
            registrar_en_sheets("Interacciones_y_Mayoristas", [
                hora_colombia(), "ENVIO NACIONAL", sender_id, datos.get("nombre"),
                telefono_final, datos.get("ciudad_direccion"), detalle_texto, etiqueta_origen
            ])
        elif evento_detectado == "ATENCION_ESPECIALIZADA":
            enviar_alertas(f"ATENCIÓN ESPECIALIZADA [{etiqueta_origen}]", resumen_msg, session_key=session_key)
            registrar_en_sheets("Interacciones_y_Mayoristas", [
                hora_colombia(), "ATENCIÓN ESPECIALIZADA", sender_id, datos.get("nombre"),
                telefono_final, datos.get("ciudad_direccion"), detalle_texto, etiqueta_origen
            ])
    elif not sesion.get("venta_registrada"):
        reiniciar_temporizador_embudo(session_key)
        programar_remarketing(session_key)

def procesar_respuesta_bot(sender_id, mensaje_usuario, page_id=None, canal="messenger", es_referral=False):
    session_key, sesion = obtener_o_crear_sesion(sender_id, page_id, canal=canal)
    cancelar_recuperacion(session_key)
    cancelar_segunda_tanda_fotos(session_key)

    # Respaldo anti-deploy: si no está en RAM, verifica pedidos recientes (<72h) en Google Sheets
    if not sesion.get("sheets_verificado") and not sesion.get("venta_registrada") and len(sesion["historial"]) == 0:
        verificar_pedido_reciente_en_sheets(session_key, sesion)

    # --- MEMORIA INTELIGENTE DE 72 HORAS (CON PROTECCIÓN DE COMPRADORES) ---
    ahora_ts = time.time()
    tiempo_inactivo = ahora_ts - sesion.get("ultima_interaccion", ahora_ts)
    tiene_historial = len(sesion["historial"]) > 0
    reingreso_anuncio_comprador = False

    if sesion.get("venta_registrada"):
        if tiempo_inactivo > EXPIRACION_SESION_SEGUNDOS:
            print(f"🔄 Sesión de comprador expirada (>72h) para {session_key}. Reiniciando a Turno 1.", flush=True)
            reiniciar_sesion_en_ram(session_key, sesion, actualizar_tg=True, marcar_sheets_verificado=True)
        else:
            if es_referral:
                reingreso_anuncio_comprador = True
    else:
        if tiene_historial and (tiempo_inactivo > EXPIRACION_SESION_SEGUNDOS or es_referral):
            motivo_reset = "reingreso por anuncio" if es_referral else "inactividad >72h"
            print(f"🔄 Reiniciando sesión a Turno 1 para {session_key} ({motivo_reset}).", flush=True)
            reiniciar_sesion_en_ram(session_key, sesion, actualizar_tg=True)

    sesion["ultima_interaccion"] = ahora_ts
    sesion["historial"].append(f"Cliente: {mensaje_usuario}")
    total_msgs_cliente = len([m for m in sesion["historial"] if m.startswith("Cliente:")])
    es_primera_interaccion = (total_msgs_cliente == 1) and not sesion.get("venta_registrada")
    espejo_telegram(session_key, sesion, "entrada", mensaje_usuario)

    # Sincronización CRM visual en Telegram
    if sesion.get("venta_registrada"):
        actualizar_tema_tg(session_key, sesion, "confirmada")
    elif (
        total_msgs_cliente >= 2
        and not sesion.get("derivado")
        and not sesion.get("no_interesado")
    ):
        actualizar_tema_tg(session_key, sesion, "caliente")
        if not sesion.get("alerta_lead_caliente") and not sesion.get("modo_humano"):
            sesion["alerta_lead_caliente"] = True
            enviar_telegram_raw(
                f"🔥 LEAD CALIENTE (Turno 2) — {sender_id} respondió y sigue en el embudo.\n"
                "Si hace una objeción de precio o duda específica, responde directo en este tema para atenderlo manualmente (luego escribe /bot para reactivar la IA).",
                session_key=session_key
            )

    if sesion.get("modo_humano"):
        return

    # --- GALERÍA INTELIGENTE AUTOMÁTICA POR CATEGORÍA (SIN REPETIR) ---
    categoria_detectada = detectar_categoria_mensaje(mensaje_usuario)
    pide_fotos_explicito = cliente_pide_fotos(mensaje_usuario)
    categorias_mostradas = sesion.setdefault("categorias_mostradas", set())

    fotos_disparadas_codigo = False
    if categoria_detectada != "no_catalogo":
        if es_primera_interaccion:
            cat_inicial = categoria_detectada or "combo"
            fotos_disparadas_codigo = despachar_fotos_galeria(session_key, sesion, cat_inicial, cantidad=2, motivo="Turno 1")
            if cat_inicial == "combo":
                programar_segunda_tanda_combo_pampas(session_key)
        elif categoria_detectada and categoria_detectada not in categorias_mostradas:
            # Consulta un producto nuevo (ej. lámparas o cojines, incluso después de comprar pampas)
            fotos_disparadas_codigo = despachar_fotos_galeria(session_key, sesion, categoria_detectada, cantidad=2, motivo="nueva categoría")
        elif pide_fotos_explicito:
            # Pide fotos / más fotos / otros modelos -> entrega 2 fotos aún no vistas
            cat_objetivo = categoria_detectada or sesion.get("ultima_categoria") or "combo"
            fotos_disparadas_codigo = despachar_fotos_galeria(session_key, sesion, cat_objetivo, cantidad=2, motivo="solicitud de fotos")

    nombre_pagina = sesion["nombre_pagina"]
    canal_txt = "WhatsApp" if canal == "whatsapp" else "Facebook Messenger"
    instrucciones_pagina = (
        INSTRUCCIONES_SISTEMA
        .replace("{NOMBRE_TIENDA}", nombre_pagina)
        .replace("{CANAL}", canal_txt)
    )

    # --- CONSTRUCCIÓN DEL CONTEXTO DINÁMICO PARA LA IA ---
    notas_sistema = [contexto_hora_colombia()]

    if sesion.get("resumen_pedido_sheets"):
        notas_sistema.append(
            f"MEMORIA DE PEDIDO CONFIRMADO RECIENTE (recuperado de base de datos): {sesion['resumen_pedido_sheets']}. "
            "El cliente YA tiene este pedido programado; no pidas sus datos de nuevo ni repitas Turno 1."
        )
    if reingreso_anuncio_comprador:
        notas_sistema.append(
            "NOTA DE REINGRESO: Este cliente YA tiene un pedido confirmado reciente y acaba de escribir entrando de nuevo desde un anuncio. "
            "Salúdalo reconociendo su pedido ya programado y pregúntale con amabilidad si desea adicionar algo al envío actual o hacer un pedido aparte."
        )
    if es_primera_interaccion:
        if categoria_detectada in (None, "combo"):
            notas_sistema.append(
                "CANDADO ESTRICTO TURNO #1: Este es el PRIMER mensaje del cliente. Aunque el texto del anuncio ya mencione "
                "'60 cm', 'mañana', 'quiero apartar' o 'Bogotá/Soacha', tienes PROHIBIDO saltar al Turno 2 o 3 y PROHIBIDO pedir barrio, "
                "dirección, nombre o mostrar liquidación. Entrega únicamente el bloque de TURNO 1 (disponibilidad, precio del combo $119.500 + domicilio, "
                "garantía 100% contraentrega sin riesgo y cierra SOLO con la micro-pregunta de espacio: '¿Lo estás buscando para sala, comedor o recibidor?')."
            )
        else:
            notas_sistema.append(
                "CANDADO TURNO #1 (OTRO PRODUCTO): Este es el PRIMER mensaje del cliente consultando un artículo específico del catálogo. "
                "Cotízalo directamente con precios exactos y garantía 100% contraentrega, sin pedir barrio ni dirección todavía, y cierra con UNA micro-pregunta sencilla."
            )
    if fotos_disparadas_codigo:
        notas_sistema.append(
            "NOTA DE FOTOS: El sistema acaba de enviar automáticamente 2 fotos reales del producto consultado al cliente en este turno; "
            "no incluyas etiquetas [FOTO:] en tu respuesta."
        )

    bloque_contexto = "\n".join(f"- {n}" for n in notas_sistema)
    historial_formateado = "\n".join(sesion["historial"])
    prompt_conversacion = (
        "Contexto en tiempo real del sistema:\n"
        f"{bloque_contexto}\n\n"
        "Historial de la conversación hasta ahora:\n"
        f"{historial_formateado}\n\n"
        f"Turno actual del Cliente: #{total_msgs_cliente}.\n"
        "Responde únicamente al último mensaje del Cliente respetando el flujo de 4 turnos, la hora real de Colombia y el catálogo oficial:"
    )

    try:
        texto_ia = llamar_gemini_con_respaldo(
            contents=prompt_conversacion,
            system_instruction=instrucciones_pagina,
            temperature=0.1
        )
        sesion["historial"].append(f"Bot: {texto_ia}")
    except Exception as e:
        print(f"Error Gemini (Contingencia activa en {nombre_pagina} - {canal}): {e}", flush=True)
        mensaje_contingencia = (
            f"¡Hola! 👋 En *{nombre_pagina}* tenemos disponibilidad inmediata con *pago 100% contraentrega* en Bogotá ($10.000) y Soacha ($15.000) — revisas tu pedido al recibirlo y ahí pagas:\n\n"
            "• Combo 5 Pampas 1,70 m + Jarrón 60 cm: $119.500 (50 cm $113.500 | 80 cm $134.500)\n"
            "• Pampas Eternizadas (tallo 1,70 m): $13.900 c/u (5 tallos $69.500)\n"
            "• Jarrones en Mimbre: 40cm ($44.900) | 50cm ($52.900) | 60cm ($59.900) | 80cm ($74.900)\n"
            "• Lámparas en Mimbre (Boho Tulum, Kaira y Nido): 40cm ($48.900) | 50cm ($58.900) | 60cm ($64.900) | 80cm ($79.900)\n"
            "• Cojines Decorativos: $27.000 c/u (3 o más a $25.000 c/u)\n\n"
            "¿Lo estás buscando para sala, comedor o recibidor?"
        )
        enviar_texto_canal(sesion, mensaje_contingencia, espejo_tg=True, session_key=session_key, direccion_espejo="bot")
        sesion["historial"].append(f"Bot (Contingencia): {mensaje_contingencia}")
        etiqueta_id = "📱 WhatsApp:" if canal == "whatsapp" else "🆔 ID Messenger:"
        enviar_alertas(
            f"AVISO CONTINGENCIA IA [{nombre_pagina} - {canal.upper()}]",
            f"{etiqueta_id} {sender_id}\n💬 Mensaje cliente: {mensaje_usuario}\n🔄 Se programó recuperación automática en 3 min.",
            session_key=session_key
        )
        programar_recuperacion_chat(session_key)
        reiniciar_temporizador_embudo(session_key)
        return

    procesar_salida_ia(session_key, sesion, texto_ia, omitir_fotos_ia=fotos_disparadas_codigo)

def buscar_sesion_por_texto(identificador):
    ident = (identificador or "").strip()
    if ident in sesiones_chat:
        return ident, sesiones_chat[ident]
    ident_digitos = re.sub(r"\D", "", ident)
    for k, s in sesiones_chat.items():
        if str(s.get("sender_id")) == ident or k.endswith(f"_{ident}"):
            return k, s
        if ident_digitos and len(ident_digitos) >= 10:
            s_digitos = re.sub(r"\D", "", str(s.get("sender_id", "")))
            if s_digitos.endswith(ident_digitos[-10:]):
                return k, s
    return None, None

def extraer_session_key_desde_reply(msg):
    """Respaldo tras reinicio de Render: intenta leer 'Key: ...' del mensaje citado en Telegram."""
    reply_texto = (msg.get("reply_to_message", {}).get("text") or "").strip()
    if not reply_texto:
        return None
    m = re.search(r"Key:\s*(\S+)", reply_texto)
    return m.group(1).strip() if m else None

# --- RUTAS DEL SERVIDOR WEBHOOK ---

@app.route("/telegram-webhook", methods=["POST"])
def webhook_telegram():
    data = request.get_json(silent=True) or {}
    msg = data.get("message") or data.get("edited_message") or {}
    if not msg:
        return "OK", 200

    if msg.get("from", {}).get("is_bot"):
        return "OK", 200

    chat_id = str(msg.get("chat", {}).get("id", "")).strip()
    if TELEGRAM_CHAT_ID and chat_id != TELEGRAM_CHAT_ID:
        return "OK", 200

    texto_tg = (msg.get("text") or "").strip()
    if not texto_tg:
        return "OK", 200

    thread_id = msg.get("message_thread_id")
    reply_id = msg.get("reply_to_message", {}).get("message_id")

    session_key = None
    if thread_id and thread_id in mapa_tg_temas:
        session_key = mapa_tg_temas[thread_id]
    elif reply_id and reply_id in mapa_tg_mensajes:
        session_key = mapa_tg_mensajes[reply_id]
    else:
        key_reply = extraer_session_key_desde_reply(msg)
        if key_reply and key_reply in sesiones_chat:
            session_key = key_reply

    # --- COMANDO /reset PARA LIMPIAR SESIÓN DE PRUEBAS ---
    if texto_tg.lower().startswith("/reset"):
        partes = texto_tg.split(maxsplit=1)
        if len(partes) > 1:
            session_key, _ = buscar_sesion_por_texto(partes[1])
        if session_key and session_key in sesiones_chat:
            sesion_obj = sesiones_chat[session_key]
            reiniciar_sesion_en_ram(session_key, sesion_obj, actualizar_tg=True, marcar_sheets_verificado=True)
            enviar_telegram_raw(
                f"🔄 Sesión reiniciada a Turno #1 para {sesion_obj['sender_id']} ({session_key}).\n"
                "Galería de fotos y flujo inicial listos para prueba.",
                session_key=session_key
            )
        else:
            aviso_url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
            payload_aviso = {
                "chat_id": TELEGRAM_CHAT_ID,
                "text": "ℹ️ No hay sesión activa en RAM para este tema (puede haberse limpiado tras un reinicio de Render). Si buscas un número específico usa: /reset 573XXXXXXXXX"
            }
            if thread_id:
                payload_aviso["message_thread_id"] = thread_id
            try:
                requests.post(aviso_url, json=payload_aviso, timeout=10)
            except Exception:
                pass
        return "OK", 200

    if texto_tg.lower().startswith("/bot") or texto_tg.lower() == "bot":
        partes = texto_tg.split(maxsplit=1)
        if len(partes) > 1:
            session_key, _ = buscar_sesion_por_texto(partes[1])
        if session_key and session_key in sesiones_chat:
            sesiones_chat[session_key]["modo_humano"] = False
            enviar_telegram_raw(f"🤖 Bot reactivado para {session_key}", session_key=session_key)
        return "OK", 200

    if texto_tg.lower().startswith("/responder"):
        partes = texto_tg.split(maxsplit=2)
        if len(partes) == 3:
            session_key, _ = buscar_sesion_por_texto(partes[1])
            texto_a_enviar = partes[2].strip()
            if session_key and session_key in sesiones_chat and texto_a_enviar:
                sesion_obj = sesiones_chat[session_key]
                sesion_obj["modo_humano"] = True
                sesion_obj["ultima_interaccion"] = time.time()
                cancelar_remarketing(session_key)
                cancelar_recuperacion(session_key)
                cancelar_segunda_tanda_fotos(session_key)
                enviar_texto_canal(sesion_obj, texto_a_enviar, espejo_tg=True, session_key=session_key, direccion_espejo="manual")
                sesion_obj["historial"].append(f"Asesor (Manual): {texto_a_enviar}")
        return "OK", 200

    if session_key and session_key in sesiones_chat:
        sesion_obj = sesiones_chat[session_key]
        sesion_obj["modo_humano"] = True
        sesion_obj["ultima_interaccion"] = time.time()
        cancelar_remarketing(session_key)
        cancelar_recuperacion(session_key)
        cancelar_segunda_tanda_fotos(session_key)
        enviar_texto_canal(sesion_obj, texto_tg, espejo_tg=True, session_key=session_key, direccion_espejo="manual")
        sesion_obj["historial"].append(f"Asesor (Manual): {texto_tg}")

    return "OK", 200

@app.route("/", methods=["GET"])
def home():
    paginas_activas = ", ".join(p["nombre"] for p in PAGINAS_CONFIG.values()) or "Modo página única"
    estado_wa = f"Activo ({WHATSAPP_STORE_NAME})" if (WHATSAPP_TOKEN and WHATSAPP_PHONE_ID) else "Pendiente variables"
    return f"Servidor Bot Activo ✅ | Messenger: {paginas_activas} | WhatsApp: {estado_wa} | Memoria 72h + CRM Telegram + Galería JPG", 200

@app.route("/webhook", methods=["GET"])
def verificar_webhook():
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    challenge = request.args.get("hub.challenge")
    if mode == "subscribe" and token == VERIFY_TOKEN:
        return challenge, 200
    return "Token inválido", 403

@app.route("/webhook", methods=["POST"])
def recibir_mensajes():
    data = request.get_json(silent=True) or {}
    obj = data.get("object")

    # --- 1. FACEBOOK MESSENGER ---
    if obj == "page":
        for entry in data.get("entry", []):
            page_id = entry.get("id")
            for event in entry.get("messaging", []):
                if event.get("message") and event["message"].get("is_echo"):
                    continue

                sender_id = event.get("sender", {}).get("id")
                if not sender_id or sender_id == page_id:
                    continue

                if event.get("referral"):
                    ref_data = event["referral"]
                    if ref_data.get("type") == "OPEN_THREAD":
                        continue
                    ref_producto = ref_data.get("ref", "").strip()
                    if ref_producto:
                        producto_legible = ref_producto.replace("_", " ")
                        mensaje_armado = f"Hola, vengo del enlace directo por: {producto_legible} (Referencia de publicación: {ref_producto}). Muéstrame disponibilidad, precios y fotos."
                        threading.Thread(
                            target=procesar_respuesta_bot,
                            args=(sender_id, mensaje_armado, page_id, "messenger", True),
                            daemon=True
                        ).start()
                    continue

                if event.get("postback"):
                    payload_btn = event["postback"].get("payload", "")
                    titulo_boton = event["postback"].get("title", "")
                    if payload_btn == "VENTA_ESPECIALIZADA_BTN" or "especializada" in titulo_boton.lower():
                        threading.Thread(
                            target=activar_atencion_especializada,
                            args=(sender_id, page_id, "Botón Venta Especializada", "messenger"),
                            daemon=True
                        ).start()
                        continue

                    ref_producto = event["postback"].get("referral", {}).get("ref", "").strip()
                    if ref_producto:
                        producto_legible = ref_producto.replace("_", " ")
                        mensaje_armado = f"Hola, vengo del enlace directo por: {producto_legible} (Referencia de publicación: {ref_producto}). Muéstrame disponibilidad, precios y fotos."
                    elif payload_btn == "INICIAR_CHAT":
                        mensaje_armado = "Hola, me interesa conocer los productos disponibles."
                    else:
                        mensaje_armado = titulo_boton

                    if mensaje_armado:
                        threading.Thread(
                            target=procesar_respuesta_bot,
                            args=(sender_id, mensaje_armado, page_id, "messenger", bool(ref_producto)),
                            daemon=True
                        ).start()
                    continue

                if event.get("message") and not event["message"].get("is_echo"):
                    texto = event["message"].get("text", "")
                    if texto.strip().lower() in ("venta especializada", "atencion especializada", "atención especializada"):
                        threading.Thread(
                            target=activar_atencion_especializada,
                            args=(sender_id, page_id, f"Solicitud directa: {texto.strip()}", "messenger"),
                            daemon=True
                        ).start()
                        continue

                    adjuntos = event["message"].get("attachments", [])
                    contexto_producto = ""

                    for adj in adjuntos:
                        titulo_adj = adj.get("title") or adj.get("payload", {}).get("title")
                        if titulo_adj:
                            contexto_producto += f" [El cliente consulta específicamente por la publicación/producto: '{titulo_adj}'. Enfócate solo en este artículo.]"

                    mensaje_final = (texto + contexto_producto).strip()
                    if mensaje_final:
                        threading.Thread(
                            target=procesar_respuesta_bot,
                            args=(sender_id, mensaje_final, page_id, "messenger", False),
                            daemon=True
                        ).start()

        return "EVENT_RECEIVED", 200

    # --- 2. WHATSAPP CLOUD API ---
    if obj == "whatsapp_business_account":
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                phone_id = value.get("metadata", {}).get("phone_number_id") or WHATSAPP_PHONE_ID
                for msg in value.get("messages", []):
                    msg_id = msg.get("id")
                    if es_mensaje_wa_duplicado(msg_id):
                        continue

                    remitente = msg.get("from")
                    if not remitente:
                        continue

                    tipo_msg = msg.get("type")
                    texto_wa = ""
                    if tipo_msg == "text":
                        texto_wa = msg.get("text", {}).get("body", "").strip()
                    elif tipo_msg == "interactive":
                        inter = msg.get("interactive", {})
                        reply = inter.get("button_reply") or inter.get("list_reply") or {}
                        texto_wa = (reply.get("title") or reply.get("id") or "").strip()
                    elif tipo_msg == "button":
                        texto_wa = (msg.get("button", {}).get("text") or "").strip()

                    ref_wa = msg.get("referral") or {}
                    es_referral = bool(ref_wa)
                    if ref_wa:
                        titulo_ref = (ref_wa.get("headline") or ref_wa.get("source_url") or ref_wa.get("source_id") or "").strip()
                        if titulo_ref:
                            extra_ref = f" [Viene de anuncio/publicación: {titulo_ref}]"
                            texto_wa = (texto_wa + extra_ref).strip() if texto_wa else f"Hola, me interesa esta publicación: {titulo_ref}"

                    if texto_wa:
                        threading.Thread(
                            target=procesar_respuesta_bot,
                            args=(remitente, texto_wa, phone_id, "whatsapp", es_referral),
                            daemon=True
                        ).start()

        return "EVENT_RECEIVED", 200

    return "EVENT_RECEIVED", 200
