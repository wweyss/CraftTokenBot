import unittest
from rub_packages import Account, PACKAGES


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.a, _ = Account().purchase("order", "optimal", 49900, "RUB")

    def test_fifo(self):
        a, _ = Account().purchase("a", "start", 19900, "RUB")
        a, _ = a.purchase("b", "optimal", 49900, "RUB")
        a, bonus = a.capture("c", 400)
        self.assertEqual((a.lots[0].free, a.lots[1].free, bonus), (0, 850, 2))
        self.assertEqual(a.request_refund("r", "b", 850)[1].kopecks, 47128)
        self.assertEqual(a.capture("c", 400), (a, 0))
        self.assertRaises(ValueError, a.capture, "c", 399)
        self.assertRaises(ValueError, a.capture, "other", 851)

    def test_all_packages(self):
        for code, p in PACKAGES.items():
            a, _ = Account().purchase("p", code, p.kopecks, "RUB")
            lot = a.lots[0]
            self.assertEqual(lot.earned, 0)
            self.assertEqual(a.capture("all", p.base)[1], p.bonus)
            self.assertEqual(sum(lot.refund_total(i+1) - lot.refund_total(i)
                                 for i in range(p.base)), p.kopecks)
        a, _ = Account().purchase("s", "studio", 249000, "RUB")
        a, bonus = a.capture("first", 8)
        self.assertEqual(bonus, 0)
        a, bonus = a.capture("next", 1)
        self.assertEqual(bonus, 1)
        self.assertEqual(a.request_refund("r", "s", 4491)[1].kopecks, 248502)

    def test_refunds(self):
        a = self.a
        for key, amount in zip("abc", (16633, 16634, 16633)):
            a, event = a.request_refund(key, "order", 300)
            self.assertEqual(event.kopecks, amount)
            self.assertEqual(a.request_refund(key, "order", 300), (a, None))
            self.assertRaises(ValueError, a.request_refund, "new", "order", 1)
            self.assertIs(a.reconcile(key, "order", amount, "unknown"), a)
            a = a.reconcile(key, "order", amount, "succeeded")
            self.assertIs(a.reconcile(key, "order", amount, "succeeded"), a)
            self.assertRaises(ValueError, a.reconcile, key, "order", amount, "failed")
        self.assertEqual(a.lots[0].free, 0)

    def test_hold(self):
        a, _ = self.a.request_refund("x", "order", 900)
        self.assertRaises(ValueError, a.capture, "bad", 1)
        self.assertRaises(ValueError, a.reconcile, "x", "other", 49900, "failed")
        self.assertEqual(a.reconcile("x", "order", 49900, "failed").lots[0].free, 900)

    def test_bad_events(self):
        self.assertEqual(self.a.purchase("order", "optimal", 49900, "RUB"), (self.a, 0))
        for args in (("order", "pro", 99000, "RUB"), ("x", "start", 19900, "XTR"),
                     ("x", "start", 199, "RUB")):
            self.assertRaises(ValueError, self.a.purchase, *args)
        for n in (True, 1.1, -3, 0, 901):
            self.assertRaises(ValueError, self.a.request_refund, "x", "order", n)
