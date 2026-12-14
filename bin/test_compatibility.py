import unittest
from copy import deepcopy

from compatibility import compare, load


class CompatibilityTest(unittest.TestCase):
    def setUp(self):
        self.old = load("""
paths:
  /articles:
    post:
      operationId: createArticle
      parameters:
        - {in: query, name: id, schema: {type: integer}}
      requestBody:
        content:
          application/json:
            schema: {$ref: '#/components/schemas/Input'}
      responses:
        "200":
          content:
            application/json:
              schema: {$ref: '#/components/schemas/Result'}
components:
  schemas:
    Input:
      type: object
      properties:
        title: {type: string}
    Result:
      type: object
      required: [id]
      properties:
        id: {type: integer}
        links:
          type: array
          items: {$ref: '#/components/schemas/Result'}
""")
        self.new = deepcopy(self.old)
        self.operation = self.new["paths"]["/articles"]["post"]
        self.schemas = self.new["components"]["schemas"]

    def test_recursive_reference_is_stable(self):
        self.assertEqual([], compare(self.old, self.new))

    def test_optional_fields_do_not_require_client_changes(self):
        self.schemas["Input"]["properties"]["alias"] = {"type": "string"}
        self.schemas["Result"]["properties"]["title"] = {"type": "string"}
        self.assertEqual(["addition", "addition"], [f["level"] for f in compare(self.old, self.new)])

    def test_stricter_request_and_weaker_response_are_breaking(self):
        self.schemas["Input"]["required"] = ["title"]
        self.schemas["Result"]["required"] = []
        self.operation["parameters"][0]["required"] = True
        self.operation["requestBody"]["required"] = True
        self.assertEqual(["breaking"] * 4, [f["level"] for f in compare(self.old, self.new)])

    def test_detects_removed_and_retyped_response_fields(self):
        del self.schemas["Result"]["properties"]["links"]
        self.schemas["Result"]["properties"]["id"]["type"] = "string"
        self.assertEqual({"property removed", "type changed"}, {f["change"] for f in compare(self.old, self.new)})

    def test_replaced_route_reports_both_operations(self):
        self.new["paths"]["/posts"] = self.new["paths"].pop("/articles")
        self.assertEqual(["addition", "breaking"], [f["level"] for f in compare(self.old, self.new)])

    def test_security_and_validation_changes_need_review(self):
        self.new["security"] = [{"bearer": []}]
        self.schemas["Input"]["properties"]["title"]["minLength"] = 4
        self.assertEqual(["review", "review"], [f["level"] for f in compare(self.old, self.new)])


if __name__ == "__main__":
    unittest.main()
