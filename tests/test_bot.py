import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bot  # noqa: E402

# Textos de cards copiados da pagina real de cupons da Shopee.
TODAS_QUERO = "TODAS AS LOJAS\n10% DE CASHBACK\nLimitado a R$10\nIndicado\nCondições\nEu quero"
FULL_RESGATADO = "FULL\n20% OFF\nNas compras acima de R$0 Limitado a R$20\nEstoque na Shopee\nCondições\nResgatado"
TODAS_ESGOTADO = "TODAS AS LOJAS\nR$90 OFF\nNas compras acima de R$899\nCondições\nEsgotado"
FULL_QUERO = "FULL\n20% OFF\nNas compras acima de R$0 Limitado a R$20\nEstoque na Shopee\nCondições\nEu quero"
DOACOES_QUERO = "SHOPEE DOAÇÕES\n50% DE CASHBACK\nLimitado a R$50\nProdutos selecionados\nCondições\nEu quero"
MODA_QUERO = "MODA\nR$10 OFF\nNas compras acima de R$199\nVendedores nacionais\nCondições\nEu quero"


def parse(*texts):
    return [bot.parse_card(t) for t in texts]


class ParseCard(unittest.TestCase):
    def test_extrai_campos(self):
        c = bot.parse_card(TODAS_QUERO)
        self.assertEqual(c.label, "TODAS AS LOJAS")
        self.assertEqual(c.discount, "10% DE CASHBACK")
        self.assertEqual(c.details, ("Limitado a R$10", "Indicado"))
        self.assertEqual(c.button, "Eu quero")

    def test_texto_fora_do_formato_vira_none(self):
        self.assertIsNone(bot.parse_card("so uma linha"))
        self.assertIsNone(bot.parse_card("A\nB\nC\nD\nbotao qualquer"))
        self.assertIsNone(bot.parse_card(""))


class Selecao(unittest.TestCase):
    def test_so_full_e_todas_as_lojas_com_eu_quero(self):
        cards = parse(TODAS_QUERO, FULL_RESGATADO, TODAS_ESGOTADO, DOACOES_QUERO, MODA_QUERO)
        wanted = bot.select_wanted(cards)
        self.assertEqual([c.discount for c in wanted], ["10% DE CASHBACK"])

    def test_full_com_eu_quero_entra(self):
        wanted = bot.select_wanted(parse(FULL_QUERO))
        self.assertEqual(wanted[0].label, "FULL")


class Novidade(unittest.TestCase):
    def test_primeira_leitura_avisa_tudo(self):
        wanted = bot.select_wanted(parse(TODAS_QUERO, FULL_QUERO))
        self.assertEqual(len(bot.new_cards(wanted, set())), 2)

    def test_nao_repete_enquanto_continua_disponivel(self):
        wanted = bot.select_wanted(parse(TODAS_QUERO))
        self.assertEqual(bot.new_cards(wanted, {wanted[0].key}), [])

    def test_volta_a_avisar_quando_reaparece(self):
        # Leitura 1: disponivel. Leitura 2: esgotou (estado fica vazio). Leitura 3: voltou.
        wanted = bot.select_wanted(parse(TODAS_QUERO))
        estado_apos_esgotar = set()
        self.assertEqual(len(bot.new_cards(wanted, estado_apos_esgotar)), 1)

    def test_notify_all_ignora_o_estado(self):
        wanted = bot.select_wanted(parse(TODAS_QUERO))
        self.assertEqual(len(bot.new_cards(wanted, {wanted[0].key}, notify_all=True)), 1)


class Mensagem(unittest.TestCase):
    def test_mensagem_tem_saudacao_cupom_e_link(self):
        wanted = bot.select_wanted(parse(TODAS_QUERO, FULL_QUERO))
        text = bot.message(wanted)
        self.assertTrue(text.startswith("Ei, cupom fresquinho!"))
        self.assertIn("• TODAS AS LOJAS: 10% DE CASHBACK (Limitado a R$10 · Indicado)", text)
        self.assertIn("• FULL: 20% OFF", text)
        self.assertIn(bot.URL, text)


if __name__ == "__main__":
    unittest.main()
