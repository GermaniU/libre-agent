#!/usr/bin/env bash
# Pide el token de Telegram sin mostrarlo, lo valida y reinicia el bot.
set -euo pipefail
cd "$(dirname "$0")"
read -rsp "Token de BotFather: " TOK; echo
TOK=$(printf %s "$TOK" | tr -d "[:space:]\"'")
if ! [[ "$TOK" =~ ^[0-9]{6,12}:[A-Za-z0-9_-]{30,50}$ ]]; then echo "Formato raro (${#TOK} caracteres). Debe ser 123456789:AAx... completo."; exit 1; fi
R=$(curl -s "https://api.telegram.org/bot${TOK}/getMe")
echo "$R" | python3 -c "import sys,json;d=json.load(sys.stdin);sys.exit(0) if d.get(\"ok\") else sys.exit(\"Token inválido: \"+d.get(\"description\",\"?\"))"
echo "Bot: @$(echo "$R" | python3 -c "import sys,json;print(json.load(sys.stdin)[\"result\"][\"username\"])")"
cp .env ".env.bak-$(date +%Y%m%d-%H%M%S)"
TOK="$TOK" python3 - <<PY
import os,re
p=".env"; s=open(p).read(); t=os.environ["TOK"]
s=re.sub(r"^TELEGRAM_BOT_TOKEN=.*$", "TELEGRAM_BOT_TOKEN="+t, s, flags=re.M) if re.search(r"^TELEGRAM_BOT_TOKEN=", s, re.M) else s.rstrip("\n")+"\nTELEGRAM_BOT_TOKEN="+t+"\n"
open(p,"w").write(s)
PY
chmod 600 .env
systemctl --user restart libreagent-bot.service && sleep 4
systemctl --user --no-pager -n 3 status libreagent-bot.service | tail -3
