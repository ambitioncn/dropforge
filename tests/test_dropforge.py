from __future__ import annotations

import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from dropforge.adapters.base import AdapterBlocked, AdapterError, AdapterVisible
from dropforge.adapters.fallback import BlockedFallbackAdapter
from dropforge.adapters.openclaw_browser import (
    VISIBLE_CATALOG_SCRIPT,
    OpenClawBrowserAdapter,
    OpenClawBrowserClient,
    OpenClawVisibleCatalogAdapter,
)
from dropforge.adapters.shopify import ShopifyAdapter
from dropforge.adapters.sfcc import SalesforceCommerceCloudCategoryAdapter, products_from_sfcc_category
from dropforge.config import load_config
from dropforge.engine import MonitorEngine
from dropforge.models import (
    DropTarget, MatchRule, Observation, Product, StandingPurchasePolicy, Variant,
    variant_matches_size,
)
from dropforge.state import StateStore


def target(identifier: str = "drop-one") -> DropTarget:
    return DropTarget(
        id=identifier,
        adapter="fake",
        store="https://shop.example.com",
        query="crewneck",
        interval_seconds=5,
        match=MatchRule(title="Cactus Crewneck", sizes=("L",), max_unit_price_cents=14000),
    )


PRODUCT = Product(
    id="p1",
    title="Cactus Crewneck",
    handle="cactus-crewneck",
    url="https://shop.example.com/products/cactus-crewneck",
    variants=(
        Variant("v1", "M", True, 13500, ("M",)),
        Variant("v2", "L", True, 13500, ("L",)),
    ),
)


class FakeAdapter:
    def __init__(self, products=None, delay=0):
        self.products = products or []
        self.delay = delay

    def discover(self, _target):
        time.sleep(self.delay)
        return self.products


class RaisingAdapter:
    def __init__(self, error):
        self.error = error

    def discover(self, _target):
        raise self.error


class ModelTests(unittest.TestCase):
    def test_exact_product_and_size(self):
        rule = target().match
        self.assertTrue(rule.matches_product(PRODUCT))
        self.assertEqual([item.id for item in rule.matching_variants(PRODUCT)], ["v2"])

    def test_price_ceiling(self):
        rule = MatchRule(title="Cactus Crewneck", sizes=("L",), max_unit_price_cents=10000)
        self.assertEqual(rule.matching_variants(PRODUCT), [])

    def test_decimal_shoe_sizes_are_exact(self):
        nine = Variant("v9", "US 9", True, 10000, ("9",))
        nine_half = Variant("v95", "US 9.5", True, 10000, ("9.5",))
        fraction = Variant("vf", "US 9 1/2", True, 10000)
        self.assertTrue(variant_matches_size(nine, "9"))
        self.assertFalse(variant_matches_size(nine_half, "9"))
        self.assertTrue(variant_matches_size(nine_half, "9.5"))
        self.assertTrue(variant_matches_size(fraction, "9.5"))

    def test_any_is_rejected(self):
        with self.assertRaises(ValueError):
            MatchRule(title="Any").validate()

    def test_all_products_is_explicit_and_cannot_mix_with_title(self):
        rule = MatchRule(all_products=True)
        rule.validate()
        self.assertTrue(rule.matches_product(PRODUCT))
        with self.assertRaises(ValueError):
            MatchRule(title="Cactus Crewneck", all_products=True).validate()

    def test_any_title_terms_are_or_matched(self):
        rule = MatchRule(title_any_contains=("jordan", "sneaker"))
        rule.validate()
        self.assertFalse(rule.matches_product(PRODUCT))
        shoe = Product("shoe", "Cactus Jordan Low", "shoe", "https://example.test/shoe")
        self.assertTrue(rule.matches_product(shoe))

    def test_observation_detail_does_not_change_state_digest(self):
        first = Observation("drop-one", "error", 1, detail="timeout")
        second = Observation("drop-one", "error", 2, detail="connection reset")
        self.assertEqual(first.digest, second.digest)

    def test_visible_catalog_changes_digest_without_available_candidates(self):
        first = Observation("shoes", "catalog_visible", 1, detail="AIR FORCE 1 sold out")
        second = Observation("shoes", "catalog_visible", 2, detail="NEW JORDAN stock unknown")
        self.assertNotEqual(first.digest, second.digest)
        self.assertEqual(first.candidates, ())

    def test_visible_catalog_rejects_purchase_policy(self):
        base = target()
        visible = DropTarget(
            id=base.id, adapter="shopify_visible", store=base.store, query=base.query,
            interval_seconds=base.interval_seconds, match=base.match,
            purchase=StandingPurchasePolicy(("L",), 1, 14000, "USD", "/runner", "/secret"),
        )
        with self.assertRaisesRegex(ValueError, "cannot have a purchase policy"):
            visible.validate()


class ConfigTests(unittest.TestCase):
    def test_example_config(self):
        path = Path(__file__).parents[1] / "examples" / "drops.toml"
        config = load_config(path)
        self.assertEqual(len(config.drops), 3)
        self.assertEqual(config.drops[0].match.sizes, ("L",))


class ShopifyAdapterTests(unittest.TestCase):
    def test_products_payload_is_normalized(self):
        adapter = ShopifyAdapter()
        with patch.object(adapter, "_json", return_value={
            "products": [{
                "id": 10,
                "title": "Cactus Crewneck",
                "handle": "cactus-crewneck",
                "variants": [{"id": 11, "title": "L", "available": True, "price": "135.00"}],
            }]
        }):
            products = adapter.discover(target())
        self.assertEqual(products[0].variants[0].price_cents, 13500)
        self.assertEqual(products[0].url, "https://shop.example.com/products/cactus-crewneck")

    def test_blocked_endpoints_are_reported_honestly(self):
        adapter = ShopifyAdapter()
        with patch.object(adapter, "_json", side_effect=AdapterBlocked("HTTP 403")):
            with self.assertRaises(AdapterBlocked):
                adapter.discover(target())

    def test_non_json_access_page_requires_browser(self):
        adapter = ShopifyAdapter()
        pages = [io.StringIO("challenge"), io.StringIO("challenge")]
        with patch("dropforge.adapters.shopify.urlopen", side_effect=pages):
            with self.assertRaises(AdapterBlocked):
                adapter.discover(target())


class SalesforceCommerceCloudAdapterTests(unittest.TestCase):
    MARKUP = """
    <div class="product productType-master" data-pid="p1">
      <span class="product-metadata d-none" data-pid="p1"
        data-name="NEW CROSS SOCKS" data-price="$255.00"></span>
      <a class="pdp-link-image" href="/socks/new-cross/p1.html"></a>
    </div>
    <div class="product productType-master" data-pid="p2">
      <span class="product-metadata d-none" data-pid="p2"
        data-name="OLD SOCKS" data-price=""></span>
      <a class="pdp-link-image" href="/socks/old/p2.html"></a>
      <a class="plp-price" aria-label="price-$1,200-$1,400-OLD SOCKS"></a>
      <a class="soldout">OUT OF STOCK</a>
    </div>
    """

    def test_category_tiles_are_normalized_with_stock_state(self):
        products = products_from_sfcc_category(self.MARKUP, "https://www.chromehearts.com/socks")
        self.assertEqual([item.id for item in products], ["p1", "p2"])
        self.assertEqual(products[0].title, "NEW CROSS SOCKS")
        self.assertEqual(products[0].url, "https://www.chromehearts.com/socks/new-cross/p1.html")
        self.assertEqual(products[0].variants[0].price_cents, 25500)
        self.assertTrue(products[0].variants[0].available)
        self.assertEqual(products[1].variants[0].price_cents, 120000)
        self.assertFalse(products[1].variants[0].available)

    def test_empty_category_is_reported_as_blocked(self):
        adapter = SalesforceCommerceCloudCategoryAdapter()
        with patch.object(adapter, "_html", return_value="<html></html>"):
            with self.assertRaises(AdapterBlocked):
                adapter.discover(target())

    def test_single_product_navigation_page_is_supported(self):
        markup = """
        <div class="container product-detail" data-pid="scarf1">
          <span class="product-metadata d-none" data-pid="scarf1"
            data-name="DOUBLE PEONY SCARF" data-price="1100.00"></span>
          <button class="add-to-cart" data-pid="scarf1">Add to Bag</button>
        </div>
        """
        products = products_from_sfcc_category(markup, "https://www.chromehearts.com/scarf")
        self.assertEqual(products[0].title, "DOUBLE PEONY SCARF")
        self.assertEqual(products[0].variants[0].price_cents, 110000)
        self.assertTrue(products[0].variants[0].available)


class BrowserAdapterTests(unittest.TestCase):
    def test_visible_catalog_uses_rendered_cards_only_and_never_claims_stock(self):
        class Client:
            def discover(self, _store, _label, *, script, require_headed):
                self.script = script
                self.require_headed = require_headed
                return {"status": "catalog_visible", "cards": [
                    {"key": "hero:white", "title": "AIR FORCE 1 ‘07 RS", "label": "AIR FORCE 1 ‘07 RS WHITE SOLD OUT", "sold_out": True, "action": ""},
                    {"key": "hero:jordan", "title": "NEW JORDAN", "label": "NEW JORDAN", "sold_out": False, "action": ""},
                    {"key": "product:tee", "title": "CACTUS TEE", "label": "CACTUS TEE", "sold_out": False, "action": "/products/tee"},
                ]}

        client = Client()
        shoe = target()
        shoe = DropTarget(
            id=shoe.id, adapter="shopify_visible", store=shoe.store, query=shoe.query,
            interval_seconds=shoe.interval_seconds,
            match=MatchRule(title_any_contains=("air force", "jordan"), sizes=("9.5",)),
        )
        with self.assertRaises(AdapterVisible) as caught:
            OpenClawVisibleCatalogAdapter(client).discover(shoe)
        self.assertIn("2 matching shoes", str(caught.exception))
        self.assertIn("SOLD OUT (sold out)", str(caught.exception))
        self.assertIn("NEW JORDAN (stock unknown)", str(caught.exception))
        self.assertIn(".RaffleMulti__item", client.script)
        self.assertNotIn("fetch(", client.script)
        self.assertEqual(client.script, VISIBLE_CATALOG_SCRIPT)
        self.assertTrue(client.require_headed)

    def test_scout_snapshot_tracks_nonshoe_and_action_changes(self):
        base = Observation("shoes", "catalog_visible", 1, detail="3 matching shoes", scout_snapshot=(
            ("hero:white", "AIR FORCE 1 WHITE SOLD OUT", True, ""),
            ("product:tee", "CACTUS TEE", False, "/products/tee"),
        ))
        apparel = Observation("shoes", "catalog_visible", 2, detail=base.detail, scout_snapshot=(
            ("hero:white", "AIR FORCE 1 WHITE SOLD OUT", True, ""),
            ("product:tee", "CACTUS TEE 2", False, "/products/tee"),
        ))
        action = Observation("shoes", "catalog_visible", 3, detail=base.detail, scout_snapshot=(
            ("hero:white", "AIR FORCE 1 WHITE SOLD OUT", True, "/products/air-force"),
            ("product:tee", "CACTUS TEE", False, "/products/tee"),
        ))
        self.assertNotEqual(base.digest, apparel.digest)
        self.assertNotEqual(base.digest, action.digest)
        self.assertEqual(base.candidates, ())
        self.assertEqual(len(base.public_dict()["scout_snapshot"]), 2)

    def test_visible_catalog_refuses_headless_browser_before_open(self):
        calls = []

        def runner(args, _timeout):
            calls.append(args)
            return CompletedProcess(args, 0, stdout=json.dumps({"headless": True}), stderr="")

        client = OpenClawBrowserClient(runner=runner)
        with self.assertRaisesRegex(AdapterError, "headed browser is required"):
            client.discover("https://shop.example.com", "owned-tab", require_headed=True)
        self.assertEqual(len(calls), 1)
        self.assertIn("status", calls[0])
        self.assertNotIn("open", calls[0])

    def test_visible_catalog_challenge_is_blocked_and_empty_cards_fail_closed(self):
        class Client:
            def __init__(self, payload):
                self.payload = payload

            def discover(self, _store, _label, *, script, require_headed):
                return self.payload

        with self.assertRaises(AdapterBlocked):
            OpenClawVisibleCatalogAdapter(Client({"status": "blocked", "reason": "challenge"})).discover(target())
        with self.assertRaises(AdapterError):
            OpenClawVisibleCatalogAdapter(Client({"status": "catalog_visible", "cards": []})).discover(target())

    def test_browser_payload_is_normalized_and_owned_tab_is_closed(self):
        calls = []

        def runner(args, _timeout):
            calls.append(args)
            if "open" in args:
                return CompletedProcess(
                    args, 0, stdout=json.dumps({"targetId": "raw-target-id"}), stderr=""
                )
            if "evaluate" in args:
                payload = {"result": {"value": {
                    "dropforgeVersion": 1,
                    "status": "ok",
                    "products": [{
                        "id": 10,
                        "title": "Cactus Crewneck",
                        "handle": "cactus-crewneck",
                        "variants": [{
                            "id": 11,
                            "title": "L",
                            "available": True,
                            "price": "135.00",
                        }],
                    }],
                }}}
                return CompletedProcess(args, 0, stdout=json.dumps(payload), stderr="")
            return CompletedProcess(args, 0, stdout="{}", stderr="")

        client = OpenClawBrowserClient(profile="test-profile", runner=runner)
        products = OpenClawBrowserAdapter(client).discover(target())
        self.assertEqual(products[0].variants[0].price_cents, 13500)
        self.assertIn("open", calls[0])
        self.assertTrue(any("wait" in call for call in calls))
        evaluate_call = next(call for call in calls if "evaluate" in call)
        close_call = next(call for call in calls if "close" in call)
        self.assertIn("--browser-profile", calls[0])
        self.assertEqual(
            evaluate_call[evaluate_call.index("--target-id") + 1], "raw-target-id"
        )
        self.assertEqual(close_call[-1], "raw-target-id")

    def test_browser_challenge_is_reported_as_blocked(self):
        class Client:
            def discover(self, _store, _label):
                return {"dropforgeVersion": 1, "status": "blocked", "reason": "challenge"}

        with self.assertRaises(AdapterBlocked):
            OpenClawBrowserAdapter(Client()).discover(target())

    def test_cli_failure_does_not_expose_command_output(self):
        calls = []
        close_attempts = 0

        def runner(args, _timeout):
            nonlocal close_attempts
            calls.append(args)
            if "open" in args:
                return CompletedProcess(
                    args, 0, stdout=json.dumps({"targetId": "raw-target-id"}), stderr=""
                )
            if "close" in args:
                close_attempts += 1
                if close_attempts == 1:
                    return CompletedProcess(args, 1, stdout="{}", stderr="busy")
                return CompletedProcess(args, 0, stdout="{}", stderr="")
            return CompletedProcess(args, 1, stdout='{"token":"private"}', stderr="private")

        client = OpenClawBrowserClient(runner=runner)
        with self.assertRaisesRegex(AdapterError, "exit 1") as caught:
            client.discover("https://shop.example.com", "owned-tab")
        self.assertNotIn("private", str(caught.exception))
        self.assertIn("open", calls[0])
        self.assertEqual(sum("evaluate" in call for call in calls), 2)
        close_calls = [call for call in calls if "close" in call]
        self.assertEqual(len(close_calls), 2)
        self.assertEqual(close_calls[-1][-1], "raw-target-id")

    def test_transient_evaluate_failure_is_retried_on_same_tab(self):
        calls = []
        evaluates = 0

        def runner(args, _timeout):
            nonlocal evaluates
            calls.append(args)
            if "open" in args:
                return CompletedProcess(args, 0, stdout='{"targetId":"t-safe"}', stderr="")
            if "evaluate" in args:
                evaluates += 1
                if evaluates == 1:
                    return CompletedProcess(args, 1, stdout="{}", stderr="busy")
                return CompletedProcess(args, 0, stdout=json.dumps({"result": {"value": {
                    "dropforgeVersion": 1, "status": "ok", "products": []
                }}}), stderr="")
            return CompletedProcess(args, 0, stdout="{}", stderr="")

        payload = OpenClawBrowserClient(runner=runner).discover(
            "https://shop.example.com", "ignored-label"
        )
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(evaluates, 2)
        self.assertEqual(calls[-1][-1], "t-safe")

    def test_failed_open_recovers_a_created_labeled_tab(self):
        calls = []

        def runner(args, _timeout):
            calls.append(args)
            if "open" in args:
                return CompletedProcess(args, 1, stdout="{}", stderr="timed out")
            if "tabs" in args:
                return CompletedProcess(args, 0, stdout=json.dumps({"tabs": [{
                    "label": "owned-label", "tabId": "t-recovered"
                }]}), stderr="")
            if "evaluate" in args:
                return CompletedProcess(args, 0, stdout=json.dumps({"result": {"value": {
                    "dropforgeVersion": 1, "status": "blocked", "reason": "password"
                }}}), stderr="")
            return CompletedProcess(args, 0, stdout="{}", stderr="")

        payload = OpenClawBrowserClient(runner=runner).discover(
            "https://shop.example.com", "owned-label"
        )
        self.assertEqual(payload["status"], "blocked")
        self.assertIn("tabs", calls[1])
        evaluate_call = next(call for call in calls if "evaluate" in call)
        self.assertEqual(
            evaluate_call[evaluate_call.index("--target-id") + 1], "t-recovered"
        )
        self.assertEqual(calls[-1][-1], "t-recovered")

    def test_fallback_runs_only_for_blocked_primary(self):
        fallback = FakeAdapter([PRODUCT])
        adapter = BlockedFallbackAdapter(RaisingAdapter(AdapterBlocked("403")), fallback)
        self.assertEqual(adapter.discover(target()), [PRODUCT])
        with self.assertRaises(AdapterError):
            BlockedFallbackAdapter(RaisingAdapter(AdapterError("timeout")), fallback).discover(target())


class EngineTests(unittest.IsolatedAsyncioTestCase):
    async def test_visible_catalog_is_deduplicated_and_never_available(self):
        changes = []
        first = MonitorEngine(
            adapters={"fake": RaisingAdapter(AdapterVisible("AIR FORCE 1 sold out"))},
            state=self.state, on_change=changes.append,
        )
        next_shoe = MonitorEngine(
            adapters={"fake": RaisingAdapter(AdapterVisible("NEW JORDAN stock unknown"))},
            state=self.state, on_change=changes.append,
        )
        self.assertEqual((await first.check(target())).status, "catalog_visible")
        await first.check(target())
        await next_shoe.check(target())
        self.assertEqual(len(changes), 2)
        self.assertTrue(all(not item.candidates for item in changes))
        self.assertEqual(len(self.state.events()), 2)

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.state = StateStore(Path(self.temp.name) / "state.db")

    async def asyncTearDown(self):
        self.state.close()
        self.temp.cleanup()

    async def test_available_transition_is_deduplicated(self):
        changes = []
        engine = MonitorEngine(
            adapters={"fake": FakeAdapter([PRODUCT])}, state=self.state, on_change=changes.append
        )
        first = await engine.check(target())
        second = await engine.check(target())
        self.assertEqual(first.status, "available")
        self.assertEqual(second.status, "available")
        self.assertEqual(len(changes), 1)
        self.assertEqual(len(self.state.events()), 1)

    async def test_transient_errors_require_consecutive_confirmation(self):
        changes = []
        available = MonitorEngine(
            adapters={"fake": FakeAdapter([PRODUCT])},
            state=self.state,
            error_confirmations=3,
            on_change=changes.append,
        )
        failing = MonitorEngine(
            adapters={"fake": RaisingAdapter(AdapterError("timeout"))},
            state=self.state,
            error_confirmations=3,
            on_change=changes.append,
        )
        await available.check(target())
        await failing.check(target())
        await available.check(target())
        self.assertEqual(len(changes), 1)
        self.assertEqual(self.state.target_statuses({"drop-one": True})[0]["observation"]["status"], "available")

        await failing.check(target())
        await failing.check(target())
        await failing.check(target())
        self.assertEqual([item.status for item in changes], ["available", "error"])

    async def test_targets_are_checked_concurrently(self):
        engine = MonitorEngine(adapters={"fake": FakeAdapter([], delay=0.15)}, state=self.state)
        started = time.monotonic()
        await engine.once((target("drop-one"), target("drop-two")))
        self.assertLess(time.monotonic() - started, 0.27)
