#!/usr/bin/env python3
"""shobot: avisa no WhatsApp quando surge cupom disponivel na pagina de cupons da Shopee.

Regra de aviso: card com selo "FULL" ou "TODAS AS LOJAS" e botao "Eu quero".
Cards "Resgatado" ou "Esgotado" sao ignorados.

Uso:
    python3 bot.py                   # execucao normal (usada pelo GitHub Actions)
    python3 bot.py --test            # manda uma mensagem de teste com o que foi lido
    python3 bot.py --notify-all      # avisa todos os cupons disponiveis agora, mesmo ja avisados
    python3 bot.py --dry-run         # nao envia nada e nao grava estado
    python3 bot.py --profile DIR     # usa um perfil de navegador salvo (login da Shopee)
    python3 bot.py --login --profile DIR   # abre o navegador para voce entrar na Shopee

Variaveis de ambiente:
    CALLMEBOT_PHONE    numero com DDI, ex.: +5511999999999
    CALLMEBOT_APIKEY   chave recebida na ativacao do CallMeBot
    STATE_FILE         caminho do arquivo de estado (padrao: state.json ao lado do bot)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

URL = "https://shopee.com.br/m/cupom-de-desconto"
WANTED_LABELS = {"FULL", "TODAS AS LOJAS"}
AVAILABLE = "Eu quero"
KNOWN_BUTTONS = {"Eu quero", "Resgatado", "Esgotado"}
STATE_FILE = Path(os.environ.get("STATE_FILE", Path(__file__).with_name("state.json")))

# Roda dentro da pagina. As classes CSS da Shopee sao geradas (hash) e mudam, entao a
# deteccao usa so o texto: acha cada botao, sobe ate o menor ancestral que parece um card
# (5+ linhas de texto) e devolve o texto do card.
JS_EXTRACT = """() => {
  const names = new Set(['Eu quero', 'Resgatado', 'Esgotado']);
  const texts = new Set();
  for (const el of document.querySelectorAll('body *')) {
    if (el.children.length || !names.has(el.textContent.trim())) continue;
    let card = el;
    for (let i = 0; i < 8 && card.parentElement; i++) {
      card = card.parentElement;
      if (card.innerText.split('\\n').filter(s => s.trim()).length >= 5) break;
    }
    texts.add(card.innerText);
  }
  return [...texts];
}"""


class Blocked(Exception):
    """A pagina nao entregou os cupons (bloqueio, login ou mudanca de layout)."""


@dataclass(frozen=True)
class Card:
    label: str
    discount: str
    details: tuple
    button: str

    @property
    def key(self) -> str:
        return "|".join([self.label, self.discount, *self.details])

    def line(self) -> str:
        extra = " · ".join(self.details)
        return f"• {self.label}: {self.discount}" + (f" ({extra})" if extra else "")


def parse_card(text: str) -> Card | None:
    """Transforma o texto de um card em Card. Devolve None se nao tiver o formato esperado."""
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    if len(lines) < 4 or lines[-1] not in KNOWN_BUTTONS:
        return None
    body = lines[:-1]
    if body[-1].lower().startswith("condi"):
        body = body[:-1]
    if len(body) < 2:
        return None
    return Card(label=body[0].upper(), discount=body[1], details=tuple(body[2:]), button=lines[-1])


def select_wanted(cards: list[Card]) -> list[Card]:
    return [c for c in cards if c.label in WANTED_LABELS and c.button == AVAILABLE]


def new_cards(wanted: list[Card], previous: set[str], notify_all: bool = False) -> list[Card]:
    """Cupom so e novo se NAO estava disponivel na execucao anterior.

    O estado guarda apenas o que estava disponivel na ultima leitura. Assim, um cupom
    que esgota e volta (cupons diarios, reposicao de estoque) avisa de novo.
    """
    return list(wanted) if notify_all else [c for c in wanted if c.key not in previous]


def message(cards: list[Card]) -> str:
    linhas = ["Ei, cupom fresquinho! 🔥", ""]
    linhas += [c.line() for c in cards]
    linhas += ["", f"Pega aqui: {URL}"]
    return "\n".join(linhas)


def fetch_cards(profile: str | None = None, headed: bool = False, screenshot: str | None = None) -> list[Card]:
    from playwright.sync_api import TimeoutError as PWTimeout
    from playwright.sync_api import sync_playwright

    opts = dict(locale="pt-BR", timezone_id="America/Sao_Paulo", viewport={"width": 1280, "height": 900})
    with sync_playwright() as p:
        if profile:
            ctx = p.chromium.launch_persistent_context(profile, headless=not headed, **opts)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
        else:
            ctx = p.chromium.launch(headless=not headed).new_context(**opts)
            page = ctx.new_page()
        try:
            page.goto(URL, wait_until="domcontentloaded", timeout=60_000)
            try:
                page.wait_for_function("document.body.innerText.includes('Condições')", timeout=30_000)
            except PWTimeout:
                body = page.inner_text("body")[:200].replace("\n", " ")
                raise Blocked(f"cupons nao apareceram. url={page.url} titulo={page.title()!r} texto={body!r}")
            page.wait_for_timeout(1_500)
            cards = [c for c in map(parse_card, page.evaluate(JS_EXTRACT)) if c]
            if not cards:
                raise Blocked("a pagina carregou, mas nenhum card foi reconhecido (layout mudou?)")
            return cards
        finally:
            if screenshot:
                page.screenshot(path=screenshot)
            ctx.close()


def send_whatsapp(text: str) -> bool:
    phone, key = os.environ.get("CALLMEBOT_PHONE"), os.environ.get("CALLMEBOT_APIKEY")
    if not (phone and key):
        print(text, end="\n\n")
        print("(CALLMEBOT_PHONE/CALLMEBOT_APIKEY nao configurados: aviso so impresso)")
        return False
    query = urllib.parse.urlencode({"phone": phone, "apikey": key, "text": text})
    with urllib.request.urlopen(f"https://api.callmebot.com/whatsapp.php?{query}", timeout=30) as r:
        r.read()
    return True


def load_state() -> dict:
    try:
        data = json.loads(STATE_FILE.read_text())
        return {"available": list(data.get("available", [])), "blocked": bool(data.get("blocked", False))}
    except (FileNotFoundError, ValueError):
        return {"available": [], "blocked": False}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def run(args: argparse.Namespace) -> int:
    state = load_state()
    try:
        cards = fetch_cards(args.profile, args.headed, args.screenshot)
    except Blocked as exc:
        print(f"BLOQUEADO: {exc}", file=sys.stderr)
        first = not state["blocked"]
        if first and not args.dry_run:
            send_whatsapp("⚠️ shobot: a Shopee nao entregou a pagina de cupons. Sigo tentando e te aviso quando voltar.")
        if not args.dry_run:
            save_state({**state, "blocked": True})
        # Falha visivel so na primeira vez, para nao encher a caixa de e-mail com alertas repetidos.
        return 1 if first else 0

    if args.test:
        status = [f"• {c.label}: {c.discount} — {c.button}" for c in cards if c.label in WANTED_LABELS]
        text = "\n".join(
            ["🧪 Teste do shobot: o envio no WhatsApp funciona.", f"Li {len(cards)} cards na página de cupons.", ""]
            + (status or ["Nenhum card FULL/TODAS AS LOJAS na página agora."])
            + ["", f"Você só recebe aviso quando algum estiver com 'Eu quero'. {URL}"]
        )
        print(text)
        if not args.dry_run:
            send_whatsapp(text)
        return 0

    wanted = select_wanted(cards)
    fresh = new_cards(wanted, set(state["available"]), args.notify_all)
    print(f"cards lidos: {len(cards)} | FULL/TODAS AS LOJAS com 'Eu quero': {len(wanted)} | novos: {len(fresh)}")
    if state["blocked"] and not args.dry_run:
        send_whatsapp("✅ shobot: voltei a ler a pagina de cupons da Shopee.")
    if fresh:
        text = message(fresh)
        if args.dry_run:
            print(text)
        else:
            send_whatsapp(text)
    if not args.dry_run:
        save_state({"available": sorted(c.key for c in wanted), "blocked": False})
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--notify-all", action="store_true", help="avisa todos os cupons disponiveis agora")
    ap.add_argument("--test", action="store_true", help="envia uma mensagem de teste com o que foi lido, sem mexer no estado")
    ap.add_argument("--dry-run", action="store_true", help="nao envia nada e nao grava estado")
    ap.add_argument("--profile", help="pasta de perfil do navegador (mantem o login da Shopee)")
    ap.add_argument("--headed", action="store_true", help="mostra a janela do navegador")
    ap.add_argument("--login", action="store_true", help="abre o navegador para entrar na Shopee e sai")
    ap.add_argument("--screenshot", help="salva uma captura da pagina neste arquivo")
    args = ap.parse_args()
    if args.login:
        if not args.profile:
            ap.error("--login exige --profile")
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(args.profile, headless=False, locale="pt-BR")
            (ctx.pages[0] if ctx.pages else ctx.new_page()).goto(URL)
            input("Entre na sua conta da Shopee na janela aberta e depois aperte Enter aqui... ")
            ctx.close()
        return 0
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
