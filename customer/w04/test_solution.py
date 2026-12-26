"""青禾 W04 自有测试：合法标签、隔离、金额与重复运行一致性。"""
import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('solution', Path(__file__).with_name('solution.py'))
solution = importlib.util.module_from_spec(spec)
spec.loader.exec_module(solution)


def _rules():
    d = Path(__file__).resolve().parents[2] / 'artifacts/w04'
    import yaml
    return yaml.safe_load((d / 'cleaning_rules.yaml').read_text(encoding='utf-8')), str(d)


class CustomerAdapterTests(unittest.TestCase):
    def test_money_yuan_to_cents(self):
        self.assertEqual(solution._cents('99.90'), 9990)
        self.assertEqual(solution._cents('0.01'), 1)
        self.assertEqual(solution._cents('0'), 0)
        with self.assertRaises(ValueError):
            solution._cents('12.345')

    def test_dates_multi_format(self):
        self.assertEqual(solution._date('2025-03-16'), '2025-03-16')
        self.assertEqual(solution._date('2025/03/16'), '2025-03-16')
        self.assertEqual(solution._date('20250316'), '2025-03-16')
        self.assertEqual(solution._date('2026-08-03 10:33:20'), '2026-08-03')
        with self.assertRaises(ValueError):
            solution._date('2026-02-30')

    def test_legal_tags_and_contact_limit(self):
        raw = '母婴-0到3岁,待核新品,勿打电话-先留言'
        tags, notes = solution._split_tag(raw, [',', '，', ';', '；', '/', ' '], solution.LEGAL_TAGS)
        self.assertEqual(tags, ['母婴-0到3岁'])
        self.assertEqual(len(notes), 2)
        cats = [solution._note_category(n) for n in notes]
        self.assertIn('触达限制', cats)
        self.assertNotIn('触达限制', [solution._note_category('电话-上次没接')])
        self.assertEqual(solution._note_category('勿发短信-本人要求'), '触达限制')

    def test_adapt_quarantine_and_dedup(self):
        rules, rules_dir = _rules()
        tables = {
            'crm_shop.csv': {'fields': ['shop_cd', 'shop_nm', 'area'], 'rows': [
                {'source_file': 'crm_shop.csv', 'source_row': 1, 'raw': {'shop_cd': '9801', 'shop_nm': '店A', 'area': '华东'}}]},
            'crm_member_export.csv': {'fields': ['hy_id', 'join_dt', 'create_tm', 'lv', 'stat', 'src_ch', 'reg_shop', 'reg_dev', 'tag'],
                'rows': [
                {'source_file': 'crm_member_export.csv', 'source_row': 1, 'raw': {
                    'hy_id': 'QH1', 'join_dt': '2025-03-16', 'create_tm': '2025-03-16 10:42:19',
                    'lv': '普通', 'stat': '0', 'src_ch': '系统导入', 'reg_shop': '9801', 'reg_dev': '',
                    'tag': '母婴-0到3岁,勿打电话-先留言'}}]},
            'crm_order_export.csv': {'fields': ['ord_no', 'hy_id', 'shop_cd', 'ord_tm', 'ord_stat', 'amt_total', 'amt_pay', 'amt_rfd', 'qty', 'ch'],
                'rows': [
                {'source_file': 'crm_order_export.csv', 'source_row': 1, 'raw': {
                    'ord_no': 'O1', 'hy_id': 'QH1', 'shop_cd': '9801', 'ord_tm': '2026-08-03 10:33:20',
                    'ord_stat': '已支付', 'amt_total': '99.90', 'amt_pay': '79.90', 'amt_rfd': '0.00', 'qty': '2', 'ch': '门店'}},
                {'source_file': 'crm_order_export.csv', 'source_row': 2, 'raw': {
                    'ord_no': 'O1', 'hy_id': 'QH1', 'shop_cd': '9801', 'ord_tm': '2026-08-03 10:33:20',
                    'ord_stat': '已支付', 'amt_total': '99.90', 'amt_pay': '79.90', 'amt_rfd': '0.00', 'qty': '2', 'ch': '门店'}},
                {'source_file': 'crm_order_export.csv', 'source_row': 3, 'raw': {
                    'ord_no': 'O2', 'hy_id': 'QH2', 'shop_cd': '9801', 'ord_tm': '2026-08-03 10:33:20',
                    'ord_stat': '已支付', 'amt_total': '99.90', 'amt_pay': '79.90', 'amt_rfd': '0.00', 'qty': '2', 'ch': '门店'}}]},
            'crm_card_export.csv': {'fields': ['card_no', 'hy_id', 'card_kind', 'st_dt', 'ed_dt', 'stop_dt', 'pay_amt'], 'rows': []},
        }
        ctx = {'rules_dir': rules_dir, 'data_version': 'test'}
        a = solution.adapt(tables, rules, ctx)
        b = solution.adapt(tables, rules, ctx)
        self.assertEqual(a['record_counts'], b['record_counts'])
        self.assertEqual(a['tables'], b['tables'])
        self.assertEqual(a['record_counts']['order'],
                         {'read': 3, 'accepted': 1, 'quarantined': 1, 'deduplicated': 1})
        self.assertEqual(a['tables']['members'][0]['account_status'], '未激活')
        self.assertEqual(a['tables']['members'][0]['registered_channel'], '系统导入')
        self.assertEqual(a['tables']['orders'][0]['paid_cents'], 7990)
        codes = {(r['record_type'], r['reason_code']) for r in a['tables']['quarantine']}
        self.assertIn(('order', 'UNLINKED_ACCOUNT'), codes)
        self.assertTrue(any(s['status'] == 'accepted' for s in a['samples']))
        self.assertTrue(any(s['status'] == 'quarantined' for s in a['samples']))


if __name__ == '__main__':
    unittest.main()
