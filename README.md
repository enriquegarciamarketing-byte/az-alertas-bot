# AZ Inversión · Alertas Bursátiles

Bot que publica noticias flash de actualidad de mercados en el canal de Telegram **@AZ_Inversion** con el estilo de AZ. Cubre macro, bancos centrales, geopolítica (Ormuz, Irán, aranceles...), materias primas, empresas y cripto. Titular en negrita con $TICKER o bandera/emoji de categoría y un solo párrafo, sin dos puntos ni coletillas.

Cada 15 minutos GitHub Actions MIRA las fuentes, pero solo publica cuando algo lo merece
1. lee 27 fuentes (CNBC, MarketWatch, Seeking Alpha, Nikkei Asia, CoinDesk, Investing, Expansión, Cinco Días, Europa Press, Google News con Reuters, bancos centrales y geopolítica...)
2. descarta lo ya visto y lo de hace más de 2,5 horas
3. Gemini puntúa cada noticia con la escala de importancia AZ (alcance 0-3, sorpresa 0-3, magnitud 0-2, impacto inmediato 0-2). El código suma los puntos y solo publica lo que llega a 8 sobre 10 (9 de madrugada)
4. limpia el formato (dos puntos, rayas, coletillas, negritas y emojis de más)
5. deja al menos 15 min entre publicaciones salvo un 10, como mucho 2 por pasada y 12 al día
6. no repite historias, compara cada noticia con todo lo publicado en las últimas 36 horas (titular, palabras clave y tema) y descarta las que ya se han contado aunque vengan con otras palabras. Solo deja pasar un giro gordo del mismo tema si es un 10 y el titular es distinto

## Empresas de la cartera

Además de la actualidad general, el bot vigila las empresas de la cartera AZ (`cartera` en config.json): AST SpaceMobile, Oklo, District Metals, Itafos, Global Ship Lease, Grab, Alibaba, JD.com, Nextil, Amper y OHLA.

- tienen sus propias búsquedas en Google News (últimas 6 horas), así no dependen de que salgan en CNBC o Expansión
- su listón es **6 sobre 10** (7 de madrugada) en vez de 8, porque al ser pequeñas nunca llegarían a 8 con la escala general
- no esperan los 15 minutos entre publicaciones y pueden salir como segunda noticia de una pasada
- solo cuentan si la empresa es la protagonista y el titular lleva su ticker, una mención de pasada no vale

Para añadir o quitar una empresa, edita la lista `companies` de `cartera`. `aliases` se buscan en los titulares sin distinguir mayúsculas, `codes` tal cual (tickers) y `q` es la búsqueda de Google News. Con `"propio": true` la empresa tiene un feed para ella sola (las que generan muchísimas noticias, como Alibaba).

Cada noticia sale con el texto arriba y un GIF de marca debajo (`tarjeta.py`), con la cifra, qué es y qué supone para el lector. Las cifras del GIF tienen que salir en el texto y, si algo no cuadra, se usa una versión más simple con el titular. Si el GIF falla va la imagen fija, y si también falla, solo el texto. En config.json, `"tarjeta_animada": false` deja la imagen fija y `"tarjeta": false` la quita. Las fuentes y el logo están en `marca/`.

Con la tarjeta apagada, `"source_link": true` añade "🔗 Fuente [medio]" con la vista previa de la noticia original, y `"images": true` activa fotos de Pixabay.

Las noticias de acciones llevan $TICKER. El resto (macro, Fed, Ormuz, petróleo, cripto...) va sin ticker, con bandera o emoji de categoría.

## Coste 0 €

- **GitHub Actions** gratis e ilimitado en repositorio público. Los secretos no se ven aunque el repo sea público.
- **Gemini** en capa gratuita. La clave se crea en Google AI Studio **sin activar facturación**, así que no hay forma de que te cobren. Si se acaba la cuota del día, el bot prueba el siguiente modelo gratuito y si no hay ninguno espera al día siguiente.
- **Telegram** gratis.

No actives nunca la facturación en el proyecto de Google Cloud de la clave.

## Secretos (Settings → Secrets and variables → Actions)

| Nombre | Valor |
|---|---|
| `TELEGRAM_BOT_TOKEN` | token de Alertas Bursátiles (BotFather → /mybots → API Token) |
| `GEMINI_API_KEY` | clave de aistudio.google.com/apikey |
| `PIXABAY_API_KEY` | opcional, fotos de reserva de Pixabay |
| `PEXELS_API_KEY` | opcional, segunda fuente de fotos si algún día tienes clave de Pexels |

## Probar

Actions → Alertas Bursátiles → Run workflow
- `test` publica ya la mejor noticia disponible en el canal
- `dry` no publica nada ni toca la memoria del bot, enseña en el log lo que habría publicado y deja los GIF en Artifacts, en el archivo `prueba`
- `normal` igual que la ejecución automática

## Ajustes (config.json)

- `min_score`, `min_score_night` nota mínima en la escala AZ (8 por defecto, 9 de madrugada; subir a 9 = solo noticias muy gordas)
- `max_posts_per_run`, `daily_post_cap`, `min_minutes_between_posts` volumen y ritmo
- `no_repeat_hours` horas durante las que una historia ya publicada no se repite (36)
- `breaking_score` nota a partir de la cual una noticia sale aunque se acabe de publicar otra
- `feeds` añadir o quitar fuentes
- `models` orden de modelos gratuitos de Gemini
- El estilo de redacción está en `prompt.md`

## Pausar

Actions → Alertas Bursátiles → menú `···` → Disable workflow.

## Brief diario (brief.py)

Todos los días a las 7.45 hora de España publica en el canal el brief de 8 posts, cada uno con su tarjeta AZ (1080x1350, generada por código con Barlow y el isotipo `az_logo.png`, sin imágenes de terceros).

1. La historia del día, con la cabecera AZ NEWS y el termómetro del VIX
2. El concepto del día
3-6. En contexto 1/4 a 4/4, de sectores distintos
7. Cómo te afecta, con S&P 500, Euríbor 12 meses y Brent (datos de Yahoo Finance y euribor-rates.eu, nunca inventados por el modelo)
8. Dato curioso

Gemini redacta con las reglas de `brief_prompt.md` a partir de las noticias de 24 h. `brief_state.json` guarda lo publicado para no repetir historia, protagonista, concepto (30 días) ni dato curioso.

Probar en Actions → Brief diario AZ News → Run workflow
- `dry` no publica, deja los 8 textos en el log y las 8 imágenes en Artifacts
- `test` publica ya en el canal

## Radar de otros canales

En `config.json`, `radar.canales` lista los canales públicos de Telegram que sirven de aviso. El bot solo lee su titular para saber qué buscar. Cada aviso tiene que confirmarlo un medio (los feeds o Google News) y se redacta con los datos de ese medio. Su texto no llega al modelo ni se publica. Lo que nadie confirma se descarta y queda en el log.

Si GitHub se salta pasadas, el bot amplía la ventana hasta `max_hueco_minutes` y puede sacar hasta `ponerse_al_dia_posts` noticias de una vez.
