import unittest

from jobapplier.connectors import custom


class CustomConnectorRegistryTest(unittest.TestCase):
    def test_microsoft_connector_is_registered(self):
        self.assertIs(custom.REGISTRY["microsoft"], custom.microsoft)


if __name__ == "__main__":
    unittest.main()
