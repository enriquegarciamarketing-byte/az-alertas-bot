#!/usr/bin/env python3
"""Publica noticias ya redactadas y revisadas, con el mismo formato y GIF que las automáticas.

Se deja un archivo en manual/, por ejemplo manual/2026-12-29-1730.json, con una lista de
  {"text": "**titular**\n\npárrafo", "category": "empresas", "tema": "google gemini robo", "tarjeta": {...}}
Al subirlo se publican en orden. Lo publicado queda en la memoria del bot, así ni se repite
aquí ni lo vuelve a sacar la pasada automática. MODE=dry solo lo enseña.
"""
import datetime as dt
import glob
import json
import os
import sys
import time

import bot
import tarjeta


def main():
    if bot.MODE != "dry" and not bot.TG_TOKEN:
        sys.exit("Falta el secreto TELEGRAM_BOT_TOKEN")
    st = bot.load_state()
    hechos = st.setdefault("manual", [])
    ahora = dt.datetime.now(bot.TZ_ES)
    fallos = 0
    for ruta in sorted(glob.glob(os.path.join(bot.BASE, "manual", f"{ahora:%Y-%m-%d}*.json"))):
        with open(ruta, encoding="utf-8") as fh:
            posts = json.load(fh)
        for n, p in enumerate(posts, 1):
            clave = f"{os.path.basename(ruta)}#{n}"
            if clave in hechos:
                continue
            text = bot.lint(p["text"], p.get("category", ""))
            if not text:
                bot.log(f"  {clave} descartada por formato")
                continue
            cand = {"title": text.split("\n")[0], "tema": p.get("tema", "")}
            viejo, por = bot.already_told(st, cand, bot.CFG.get("no_repeat_hours", 36))
            if viejo:
                bot.log(f"  {clave} ya estaba publicada ({por}) · {viejo['title'][:70]}")
                continue
            gif, foto = tarjeta.crea(p.get("tarjeta"), text, p.get("category", ""), ahora, bot.log)
            bot.log(f"\n--- {clave} ---\n{text}\n")
            if bot.MODE == "dry":
                os.makedirs(bot.PRUEBA_DIR, exist_ok=True)
                for ext, c in (("mp4", gif), ("png", foto), ("txt", text.encode())):
                    if c:
                        with open(os.path.join(bot.PRUEBA_DIR, f"manual_{n}.{ext}"), "wb") as fh:
                            fh.write(c)
                continue
            if not bot.send_telegram(text, foto, None, gif):
                fallos += 1
                continue
            hechos.append(clave)
            st["posted"].append({"d": f"{ahora:%Y-%m-%d}", "t": int(time.time()), "c": p.get("category", "?"),
                                 "tema": p.get("tema", ""), "title": text.split("\n")[0].strip("*")})
            bot.web_store.add_flash(text, p.get("category", ""), time.time(), bot.TZ_ES)
            bot.save_state(st)
            time.sleep(bot.CFG["seconds_between_posts"])
    if fallos:
        sys.exit(f"{fallos} no se han podido publicar")


if __name__ == "__main__":
    main()
