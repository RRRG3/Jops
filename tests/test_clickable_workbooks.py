import unittest

from openpyxl import Workbook

from scripts.export_clickable_workbooks import fields_for, write_sheet


class ClickableWorkbookTests(unittest.TestCase):
    def test_visible_job_links_use_native_excel_hyperlinks(self):
        url = "https://example.com/jobs/123?source=board&role=engineer"
        row = {"company": "Example", "title": "Software Engineer", "url": url}
        fields = fields_for([row], "title")
        wb = Workbook()
        write_sheet(wb, "All", [row], fields, "title", "url")
        ws = wb["All"]
        self.assertEqual(ws.cell(2, fields.index("clickable_link") + 1).value, "Open job listing")
        for field in ("title", "clickable_link", "url"):
            cell = ws.cell(2, fields.index(field) + 1)
            self.assertEqual(cell.hyperlink.target, url)
            self.assertNotEqual(cell.data_type, "f")

    def test_manual_portal_links_are_visible(self):
        url = "https://example.com/search?q=data+engineer"
        row = {"company": "Example", "query": "data engineer", "search_url": url}
        fields = fields_for([row], "query")
        wb = Workbook()
        write_sheet(wb, "All", [row], fields, "query", "search_url")
        ws = wb["All"]
        self.assertEqual(ws.cell(2, fields.index("clickable_link") + 1).value, "Open search results")
        self.assertEqual(ws.cell(2, fields.index("query") + 1).hyperlink.target, url)

    def test_column_order_retains_raw_url_and_removes_csv_formula(self):
        fields = fields_for([dict(company="Example", title="Engineer", job_role_hyperlink="formula", url="https://example.com")], "title")
        self.assertEqual(fields, ["sector_group", "company", "title", "clickable_link", "url"])


if __name__ == "__main__":
    unittest.main()
