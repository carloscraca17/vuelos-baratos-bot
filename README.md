# Bot de vuelos baratos a Europa ✈️

Busca vuelos ida y vuelta de **20 a 28 días** a **cualquier ciudad de Europa** en **todo 2027**, saliendo de Buenos Aires, São Paulo, Río, Santiago o Montevideo. Compara siempre el **total puerta a puerta desde Buenos Aires** (suma el posicionamiento si sale de otra ciudad).

**Objetivo:** igualar o mejorar **USD 434**, el boleto Ethiopian/TAP BUE → GRU → OPO de feb-mar 2026.

Te avisa por **Telegram**:
- 🚨 **GOLAZO**: total ≤ USD 434
- 👀 **Cerca**: total ≤ USD 520
- 🗓 **Resumen diario** con el top 5 aunque no haya golazo

Corre solo en **GitHub Actions** cada 6 horas, así que no necesita tu compu prendida.

---

## Cómo funciona

1. **Barrido masivo (Travelpayouts / Aviasales, gratis).** Para cada origen y cada mes de 2027 pide "lo más barato a cualquier destino" y se queda con Europa. Después, en las rutas prometedoras, trae todas las combinaciones de fechas.
2. **Filtros:**
   - estadías de 20 a 28 días;
   - fuera Reino Unido, Irlanda, Serbia, Moldavia y Rusia, por temas de visa;
   - fuera escalas en EE.UU., Canadá, Reino Unido o Australia.
3. **Verificación con Google Flights (SerpApi, opcional).** Confirma el precio real y las escalas de los candidatos más baratos. También prueba **multidestinos**, por ejemplo entrar por Oporto y volver desde Madrid.
4. **Memoria.** `estado.json` guarda lo que ya te avisó. Solo vuelve a avisar si el precio baja USD 20 o más.

> ⚠️ Los precios de Aviasales salen de una caché de búsquedas recientes: pueden tener horas de atraso y muchas tarifas no incluyen valija despachada. Por eso el bot marca "valija: verificar" o "valija ✅", y conviene tener SerpApi activo. **Antes de pagar, confirmá siempre en la web de la aerolínea.**

---

## Puesta en marcha (unos 15 minutos)

### 1. Conseguir las claves
| Clave | Dónde | Obligatoria |
|---|---|---|
| `TRAVELPAYOUTS_TOKEN` | Registrate en travelpayouts.com → Perfil → API token | Sí |
| `SERPAPI_KEY` | Registrate en serpapi.com (plan gratis) → Dashboard → API key | Recomendada |
| `TELEGRAM_BOT_TOKEN` | Hablá con @BotFather → /newbot. También podés reusar el token de tu bot de Telegram | Sí |
| `TELEGRAM_CHAT_ID` | Mandale un mensaje a tu bot y abrí `https://api.telegram.org/bot<TOKEN>/getUpdates`: el número en `chat.id` | Sí |

### 2. Subir el bot a GitHub
1. Creá un repo **privado** en GitHub, por ejemplo `bot-vuelos-europa`.
2. Subí todos los archivos de esta carpeta, incluida `.github/workflows/vuelos.yml`.
3. En **Settings → Secrets and variables → Actions → New repository secret**, cargá las 4 claves con esos nombres exactos.
4. En **Settings → Actions → General → Workflow permissions**, marcá **Read and write permissions** (lo necesita para guardar `estado.json`).

### 3. Probarlo
Andá a **Actions → Bot vuelos Europa → Run workflow** y tildá "Forzar resumen top 5". En 1 o 2 minutos te tiene que llegar el resumen por Telegram.

### Probarlo en tu compu (opcional)
```bash
export TRAVELPAYOUTS_TOKEN=...   # y SERPAPI_KEY si la tenés
python3 bot.py --dry-run --resumen    # imprime en consola, no manda Telegram
python3 -m unittest tests/test_bot.py # tests sin internet
```

---

## Ajustes (`config.toml`)
- `precio_golazo_usd` / `precio_cerca_usd`: los umbrales de alerta.
- `meses`, `estadia_min_dias`, `estadia_max_dias`: las fechas.
- `[origenes]`: costo de posicionamiento desde Buenos Aires para cada ciudad de salida.
- `sumar_si_no_hay_valija_usd`: ponelo en 70-100 si querés comparar como si toda tarifa incluyera valija.
- `[serpapi] max_busquedas_por_mes`: ajustalo al cupo de tu plan para no pasarte.
- `[open_jaw] pares`: las combinaciones de multidestino que prueba.
