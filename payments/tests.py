from decimal import Decimal
from unittest import mock

from django.test import TestCase, override_settings

from foods.forms import CheckoutForm
from foods.models import Category, Food, Order
from payments.models import PaymentSetting, SquareTransaction, Transaction
from payments.square import PaymentError, charge_square_order


class PaymentSettingTests(TestCase):
    def test_env_fallback_and_sandbox_config(self):
        setting = PaymentSetting.get_solo()
        setting.square_sandbox_application_id = ""
        setting.square_sandbox_access_token = ""
        setting.square_sandbox_location_id = ""
        setting.square_environment = PaymentSetting.SANDBOX
        with override_settings(
            SQUARE_SANDBOX_APPLICATION_ID="env-app",
            SQUARE_SANDBOX_ACCESS_TOKEN="env-token",
            SQUARE_SANDBOX_LOCATION_ID="env-loc",
        ):
            config = setting.active_square_config()
        self.assertEqual(config["application_id"], "env-app")
        self.assertEqual(config["access_token"], "env-token")
        self.assertEqual(config["location_id"], "env-loc")
        self.assertTrue(config["configured"])
        self.assertIn("sandbox", config["api_base"])

    def test_db_credentials_override_env(self):
        setting = PaymentSetting.get_solo()
        setting.square_environment = PaymentSetting.LIVE
        setting.square_live_application_id = "db-app"
        setting.square_live_access_token = "db-token"
        setting.square_live_location_id = "db-loc"
        with override_settings(
            SQUARE_LIVE_APPLICATION_ID="env-app",
            SQUARE_LIVE_ACCESS_TOKEN="env-token",
            SQUARE_LIVE_LOCATION_ID="env-loc",
        ):
            config = setting.active_square_config()
        self.assertEqual(config["application_id"], "db-app")
        self.assertIn("connect.squareup.com/v2", config["api_base"] + "/v2")

    def test_square_only_offered_when_enabled_and_configured(self):
        setting = PaymentSetting.get_solo()
        setting.cash_enabled = True
        setting.square_enabled = False
        self.assertEqual(setting.available_payment_methods(), ["cash"])
        setting.square_enabled = True
        setting.square_environment = PaymentSetting.SANDBOX
        setting.square_sandbox_application_id = "app"
        setting.square_sandbox_access_token = "token"
        setting.square_sandbox_location_id = "loc"
        self.assertEqual(setting.available_payment_methods(), ["cash", "square"])


class SquareChargeTests(TestCase):
    def setUp(self):
        category = Category.objects.create(name="Grill")
        food = Food.objects.create(category=category, name="Burger", price=Decimal("12.50"))
        self.order = Order.objects.create(
            full_name="Test Guest",
            phone="+61400000000",
            fulfillment_method=Order.DELIVERY,
            address="1 Test St",
            payment_method=Order.SQUARE,
        )
        from foods.models import OrderItem

        OrderItem.objects.create(order=self.order, food=food, quantity=2)
        setting = PaymentSetting.get_solo()
        setting.square_enabled = True
        setting.square_environment = PaymentSetting.SANDBOX
        setting.square_sandbox_application_id = "app"
        setting.square_sandbox_access_token = "token"
        setting.square_sandbox_location_id = "loc"
        setting.save()

    @mock.patch("payments.square.create_square_payment")
    def test_successful_square_charge_records_both_tables(self, mocked_payment):
        mocked_payment.return_value = {
            "id": "pay_123",
            "order_id": "ord_123",
            "location_id": "loc",
            "status": "COMPLETED",
            "receipt_url": "https://example.com/receipt",
            "card_details": {"card": {"card_brand": "VISA", "last_4": "1111"}},
        }
        transaction, square_tx = charge_square_order(self.order, "nonce-123")
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, Order.PAYMENT_PAID)
        self.assertEqual(transaction.provider, Transaction.PROVIDER_SQUARE)
        self.assertEqual(transaction.status, Transaction.STATUS_COMPLETED)
        self.assertEqual(transaction.provider_reference, "pay_123")
        self.assertEqual(transaction.amount, Decimal("25.00"))
        self.assertEqual(square_tx.card_brand, "VISA")
        self.assertEqual(square_tx.card_last4, "1111")
        self.assertEqual(transaction.square, square_tx)

    @mock.patch("payments.square.create_square_payment")
    def test_failed_square_charge_is_recorded_and_raises(self, mocked_payment):
        mocked_payment.side_effect = PaymentError("Card declined")
        with self.assertRaises(PaymentError):
            charge_square_order(self.order, "bad-nonce")
        transaction = Transaction.objects.get(order=self.order)
        self.assertEqual(transaction.status, Transaction.STATUS_FAILED)
        self.assertEqual(SquareTransaction.objects.get(transaction=transaction).status, "FAILED")


class CheckoutPaymentChoiceTests(TestCase):
    def test_cash_only_when_square_disabled(self):
        setting = PaymentSetting.get_solo()
        setting.cash_enabled = True
        setting.square_enabled = False
        setting.save()
        form = CheckoutForm()
        values = [value for value, _ in form.fields["payment_method"].choices]
        self.assertEqual(values, [Order.CASH])

    def test_square_choice_requires_nonce(self):
        setting = PaymentSetting.get_solo()
        setting.cash_enabled = True
        setting.square_enabled = True
        setting.square_environment = PaymentSetting.SANDBOX
        setting.square_sandbox_application_id = "app"
        setting.square_sandbox_access_token = "token"
        setting.square_sandbox_location_id = "loc"
        setting.save()
        form = CheckoutForm(
            data={
                "full_name": "Guest",
                "email": "guest@example.com",
                "phone": "+61400000000",
                "fulfillment_method": Order.DELIVERY,
                "address": "1 Test St",
                "payment_method": Order.SQUARE,
                "square_nonce": "",
                "note": "",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("payment_method", form.errors)
