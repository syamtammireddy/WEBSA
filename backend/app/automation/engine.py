from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urljoin

from playwright.async_api import BrowserContext, Page

from app.automation.browser_pool import browser_pool
from app.automation.locators import resolve_locator
from app.core import amazon
from app.core.config import settings
from app.schemas.test import TestStep


@dataclass
class EngineOptions:
    run_id: str
    browser: str
    headless: bool | None
    session_state_path: str | None
    save_session_path: str | None
    max_retries: int


@dataclass
class StepRunResult:
    step_index: int
    action: str
    target: str | None
    value: Any | None
    status: str
    message: str
    screenshot_path: str | None
    duration_ms: int
    started_at: datetime
    ended_at: datetime


LogCallback = Callable[[str, dict[str, Any] | None], Awaitable[None]]
StepCallback = Callable[[StepRunResult], Awaitable[None]]


class PlaywrightEngine:
    """Interprets structured JSON steps with Playwright instead of executing AI code."""

    def __init__(self, on_log: LogCallback, on_step: StepCallback) -> None:
        self.on_log = on_log
        self.on_step = on_step

    async def execute(self, steps: list[TestStep], options: EngineOptions) -> tuple[int, int]:
        default_timeout = (
            settings.PRODUCTION_TIMEOUT_MS if settings.ENV == "production" else settings.DEFAULT_TIMEOUT_MS
        )
        context = await browser_pool.new_context(
            browser_name=options.browser,
            headless=options.headless,
            storage_state_path=options.session_state_path,
        )
        passed = 0
        failed = 0
        try:
            page = await context.new_page()
            page.set_default_timeout(default_timeout)
            for index, step in enumerate(steps, start=1):
                await self.on_log(
                    f"Step {index}: {step.action.value}",
                    {"step_index": index, "step": step.model_dump(mode="json")},
                )
                result = await self._run_step_with_retries(page, step, index, options)
                await self.on_step(result)
                if result.status == "passed":
                    passed += 1
                else:
                    failed += 1
                    break

            if options.save_session_path:
                await self._save_storage_state(context, options.save_session_path)
                await self.on_log("Saved browser session state", {"path": options.save_session_path})
        finally:
            await context.close()

        return passed, failed

    async def _run_step_with_retries(
        self,
        page: Page,
        step: TestStep,
        index: int,
        options: EngineOptions,
    ) -> StepRunResult:
        started_at = datetime.now(timezone.utc)
        started = time.perf_counter()
        screenshot_path: str | None = None
        last_error: Exception | None = None

        for attempt in range(options.max_retries + 1):
            try:
                if attempt:
                    await self.on_log(f"Retrying step {index} (attempt {attempt + 1})", None)
                    await page.wait_for_timeout(600)
                message, screenshot_path = await self._execute_action(page, step, options.run_id, index)
                if not amazon.is_amazon_url(page.url):
                    raise RuntimeError("The browser navigated away from Amazon.")
            except Exception as exc:
                last_error = exc
                continue

            if settings.EVIDENCE_SCREENSHOTS and screenshot_path is None:
                try:
                    screenshot_path = await self._screenshot(page, options.run_id, index, "evidence")
                except Exception:
                    await self.on_log(f"Could not capture evidence for step {index}", None)
            message = await self._with_page_evidence(page, message)
            return StepRunResult(
                step_index=index,
                action=step.action.value,
                target=step.target,
                value=step.value,
                status="passed",
                message=message,
                screenshot_path=screenshot_path,
                duration_ms=int((time.perf_counter() - started) * 1000),
                started_at=started_at,
                ended_at=datetime.now(timezone.utc),
            )

        screenshot_path = await self._capture_failure(page, options.run_id, index)
        ended_at = datetime.now(timezone.utc)
        return StepRunResult(
            step_index=index,
            action=step.action.value,
            target=step.target,
            value=step.value,
            status="failed",
            message=str(last_error),
            screenshot_path=screenshot_path,
            duration_ms=int((time.perf_counter() - started) * 1000),
            started_at=started_at,
            ended_at=ended_at,
        )

    async def _execute_action(self, page: Page, step: TestStep, run_id: str, index: int) -> tuple[str, str | None]:
        default_timeout = (
            settings.PRODUCTION_TIMEOUT_MS if settings.ENV == "production" else settings.DEFAULT_TIMEOUT_MS
        )
        timeout = step.timeout_ms or default_timeout
        action = step.action.value
        if action != "open_url":
            if not amazon.is_amazon_url(page.url):
                raise ValueError("Browser actions must take place on Amazon.")
            await self._handle_common_interstitials(page)

        if action == "open_url":
            url = self._normalize_url(str(step.value or step.target or ""))
            if not amazon.is_amazon_url(url):
                raise ValueError("Use an Amazon URL for navigation.")
            response = await page.goto(url, wait_until="commit", timeout=timeout)
            if response is not None and response.status >= 400:
                raise RuntimeError(f"Opening {url} returned HTTP {response.status}")
            if not amazon.is_amazon_url(page.url):
                raise RuntimeError("The browser navigated away from Amazon.")
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=min(timeout, 12000))
            except Exception:
                pass
            try:
                await page.wait_for_load_state("networkidle", timeout=min(timeout, 5000))
            except Exception:
                pass
            await self._handle_common_interstitials(page)
            return f"Opened {url}", None

        if action == "click":
            locator = await resolve_locator(page, step.target, action="click")
            await locator.click(timeout=timeout)
            await self._settle_page(page, timeout)
            return f"Clicked {step.target}", None

        if action == "click_button":
            label = str(step.value or step.target or "")
            if not label:
                raise ValueError("click_button requires visible button text")
            await self._click_visible_text_or_button(page, label, timeout)
            await self._settle_page(page, timeout)
            return f"Clicked button '{label}'", None

        if action == "type":
            locator = await resolve_locator(page, step.target, action="type")
            await locator.fill(str(step.value or ""), timeout=timeout)
            return f"Typed into {step.target}", None

        if action == "search":
            locator = await resolve_locator(page, step.target or "searchbox", action="search")
            await locator.fill(str(step.value or ""), timeout=timeout)
            await locator.press("Enter", timeout=timeout)
            await page.wait_for_load_state("domcontentloaded", timeout=timeout)
            await self._settle_page(page, timeout)
            return f"Searched for {step.value}", None

        if action == "wait":
            if step.target:
                locator = await resolve_locator(page, step.target, action="wait")
                await locator.wait_for(state="visible", timeout=timeout)
                return f"Waited for {step.target}", None
            await page.wait_for_timeout(int(step.value or 1000))
            return "Waited", None

        if action == "scroll":
            amount = int(step.value or 900)
            await page.mouse.wheel(0, amount)
            await page.wait_for_timeout(350)
            return f"Scrolled {amount}px", None

        if action == "screenshot":
            path = await self._screenshot(page, run_id, index, "manual")
            return "Captured screenshot", path

        if action == "verify_text":
            text = str(step.value or step.target or "")
            if not text:
                raise ValueError("verify_text requires text in value or target")
            await page.get_by_text(text, exact=False).first.wait_for(state="visible", timeout=timeout)
            return f"Verified text: {text}", None

        if action == "verify_element":
            locator = await resolve_locator(page, step.target or str(step.value or ""), action="verify_element")
            await locator.wait_for(state="visible", timeout=timeout)
            return f"Verified element {step.target or step.value}", None

        if action == "add_to_cart":
            locator = await self._resolve_add_to_cart(page, timeout)
            await locator.click(timeout=timeout)
            await self._settle_page(page, timeout)
            await self._confirm_cart_state(page)
            return "Added item to cart and observed cart or checkout confirmation", None

        if action == "open_product":
            index = self._index_from_value(step.value)
            await self._open_product(page, index, timeout)
            await self._settle_page(page, timeout)
            return f"Opened product result #{index}", None

        if action == "set_quantity":
            quantity = int(step.value or 1)
            await self._set_quantity(page, quantity, timeout)
            return f"Set quantity to {quantity}", None

        if action == "buy_now":
            locator = await resolve_locator(page, step.target or "buy_now_button", action="buy_now", timeout_ms=3000)
            await locator.click(timeout=timeout)
            await self._settle_page(page, timeout)
            return "Clicked Buy Now", None

        if action == "login":
            await self._login(page, step.value, timeout)
            return "Submitted login form", None

        if action == "signup":
            await self._signup(page, step.value, timeout)
            return "Submitted signup form", None

        if action == "hover":
            locator = await resolve_locator(page, step.target, action="hover")
            await locator.hover(timeout=timeout)
            return f"Hovered {step.target}", None

        if action == "select_dropdown":
            locator = await resolve_locator(page, step.target, action="select_dropdown")
            await locator.select_option(str(step.value), timeout=timeout)
            await self._settle_page(page, timeout)
            return f"Selected {step.value} in {step.target}", None

        if action == "press_key":
            key = str(step.value or "Enter")
            if step.target:
                locator = await resolve_locator(page, step.target, action="press_key")
                await locator.press(key, timeout=timeout)
            else:
                await page.keyboard.press(key)
            return f"Pressed {key}", None

        if action == "sort_results":
            sort_value = self._sort_value(str(step.value or "featured"))
            locator = await resolve_locator(page, step.target or "sort_dropdown", action="sort_results")
            try:
                await locator.select_option(value=sort_value, timeout=timeout)
            except Exception:
                await locator.select_option(label=self._sort_label(str(step.value or "featured")), timeout=timeout)
            await self._settle_page(page, timeout)
            return f"Sorted results by {step.value or sort_value}", None

        if action == "filter_results":
            value = str(step.value or step.target or "").strip()
            if not value:
                raise ValueError("filter_results requires a visible filter value")
            await self._apply_filter(page, step.target, value, timeout)
            await self._settle_page(page, timeout)
            return f"Applied filter {step.target or 'filter'} = {value}", None

        if action == "verify_url":
            expected = str(step.value or step.target or "")
            if expected not in page.url:
                raise AssertionError(f"Expected URL to contain {expected}, got {page.url}")
            return f"Verified URL contains {expected}", None

        raise ValueError(f"Unsupported action: {action}")

    async def _open_product(self, page: Page, index: int, timeout: int) -> None:
        index = max(1, index)
        for page_turn in range(4):
            for _ in range(6):
                product = await self._extract_product_href(page, index)
                if product:
                    href = urljoin(page.url, product["href"])
                    await self.on_log(
                        f"Opening product #{index}: {product.get('text', href)[:120]}",
                        {"href": href, "product_text": product.get("text")},
                    )
                    await page.goto(href, wait_until="domcontentloaded", timeout=timeout)
                    return
                await page.mouse.wheel(0, 1100)
                await page.wait_for_timeout(400)

            next_candidates = [
                page.get_by_role("link", name=re.compile("next|next page", re.I)),
                page.get_by_text(re.compile("next", re.I)),
                page.locator("a.s-pagination-next"),
            ]
            clicked_next = False
            for candidate in next_candidates:
                try:
                    await candidate.first.click(timeout=1800)
                    await self._settle_page(page, timeout)
                    clicked_next = True
                    break
                except Exception:
                    continue
            if not clicked_next:
                break
        raise AssertionError(f"Could not find product result #{index} across visible result pages")

    async def _extract_product_href(self, page: Page, index: int) -> dict[str, str] | None:
        return await page.evaluate(
            """
            (targetIndex) => {
              const selectors = [
                "[data-component-type='s-search-result'] a[data-type='productTitle']",
                "[data-component-type='s-search-result'] h2 a",
                "[data-component-type='s-search-result'] a.a-link-normal.s-no-outline",
                "[data-component-type='s-search-result'] a[href*='/dp/']",
                "a[data-type='productTitle']",
                "a[href*='/dp/']"
              ];
              const seen = new Set();
              const products = [];
              for (const selector of selectors) {
                for (const anchor of document.querySelectorAll(selector)) {
                  const href = anchor.href || anchor.getAttribute('href');
                  const text = (anchor.innerText || anchor.textContent || anchor.getAttribute('aria-label') || '').trim();
                  const rect = anchor.getBoundingClientRect();
                  const key = href + '|' + text;
                  if (!href || seen.has(key)) continue;
                  if (rect.width < 20 || rect.height < 8) continue;
                  if (!/\\/dp\\/|\\/gp\\/product\\//.test(href) && !anchor.matches("[data-type='productTitle']")) continue;
                  if (text.length < 4 && !anchor.matches("[data-type='productTitle']")) continue;
                  seen.add(key);
                  products.push({ href, text: text || anchor.getAttribute('title') || 'Product result' });
                }
              }
              return products[targetIndex - 1] || null;
            }
            """,
            index,
        )

    async def _set_quantity(self, page: Page, quantity: int, timeout: int) -> None:
        quantity = max(1, min(quantity, 30))
        is_amazon = self._is_amazon_page(page)
        cart_context = await self._open_amazon_cart_for_quantity(page, timeout) if is_amazon else False

        if cart_context and await self._set_amazon_full_cart_quantity(page, quantity, timeout):
            await self._settle_page(page, timeout)
            if await self._verify_quantity(page, quantity):
                return

        if await self._set_amazon_custom_quantity(page, quantity, timeout):
            await self._settle_page(page, timeout)
            if not is_amazon or await self._verify_quantity(page, quantity):
                return

        if await self._set_native_quantity_select(page, quantity, timeout):
            await self._settle_page(page, timeout)
            if not is_amazon or await self._verify_quantity(page, quantity):
                return

        if await self._set_quantity_with_stepper(page, quantity, timeout):
            await self._settle_page(page, timeout)
            if not is_amazon or await self._verify_quantity(page, quantity):
                return

        if is_amazon and await self._verify_quantity(page, quantity):
            return

        raise AssertionError(f"Quantity control was not visible or could not be verified as {quantity}")

    async def _open_amazon_cart_for_quantity(self, page: Page, timeout: int) -> bool:
        if not self._is_amazon_page(page):
            return False

        url = page.url.lower()
        if ("/cart" in url or "/gp/cart" in url) and "smart-wagon" not in url:
            return True

        side_cart = await self._first_visible_optional(
            page,
            [
                page.locator("#ewc-content"),
                page.locator("[id*='ewc-content']"),
                page.get_by_text(re.compile("subtotal|go to cart", re.I)),
            ],
            timeout_ms=700,
        )
        if "smart-wagon" not in url and side_cart is None:
            return False

        go_to_cart = await self._first_visible_optional(
            page,
            [
                page.locator("#ewc-content a:has-text('Go to Cart')"),
                page.locator("#ewc-content a:has-text('Cart')"),
                page.locator(".ewc-go-to-cart a"),
                page.get_by_role("link", name=re.compile(r"^go to cart$|^cart$", re.I)),
                page.locator("#nav-cart"),
            ],
            timeout_ms=2500,
        )
        if go_to_cart is not None:
            try:
                await go_to_cart.click(timeout=timeout)
            except Exception:
                await go_to_cart.click(timeout=timeout, force=True)
            await self._settle_page(page, timeout)

        if ("/cart" in page.url.lower() or "/gp/cart" in page.url.lower()) and "smart-wagon" not in page.url.lower():
            return True

        try:
            await page.locator("#nav-cart").click(timeout=2200)
            await self._settle_page(page, timeout)
        except Exception:
            pass
        return ("/cart" in page.url.lower() or "/gp/cart" in page.url.lower()) and "smart-wagon" not in page.url.lower()

    async def _set_amazon_full_cart_quantity(self, page: Page, quantity: int, timeout: int) -> bool:
        selectors = [
            "#sc-active-cart select[name='quantity']",
            "[data-name='Active Items'] select[name='quantity']",
            ".sc-list-item select[name='quantity']",
            ".sc-action-quantity select[name='quantity']",
            "#ewc-content select[name='quantity']",
            "select[name='quantity']",
        ]
        for selector in selectors:
            locator = page.locator(selector).first
            try:
                await locator.wait_for(state="attached", timeout=1200)
                try:
                    await locator.select_option(value=str(quantity), timeout=timeout, force=True)
                except Exception:
                    await locator.select_option(label=str(quantity), timeout=timeout, force=True)
                await page.wait_for_timeout(1000)
                if await self._verify_quantity(page, quantity):
                    return True
            except Exception:
                continue

        if await self._set_amazon_custom_quantity(page, quantity, timeout):
            await page.wait_for_timeout(1000)
            if await self._verify_quantity(page, quantity):
                return True

        if await self._set_quantity_with_stepper(page, quantity, timeout):
            await page.wait_for_timeout(1000)
            return await self._verify_quantity(page, quantity)

        return False

    async def _set_native_quantity_select(self, page: Page, quantity: int, timeout: int) -> bool:
        try:
            locator = await resolve_locator(page, "quantity", action="set_quantity", timeout_ms=2500)
            try:
                await locator.select_option(label=str(quantity), timeout=timeout)
            except Exception:
                await locator.select_option(value=str(quantity), timeout=timeout)
            await self._settle_page(page, timeout)
            return True
        except Exception:
            return False

    async def _set_amazon_custom_quantity(self, page: Page, quantity: int, timeout: int) -> bool:
        option_index = max(quantity - 1, 0)
        selectors = [
            "#sc-active-cart .sc-action-quantity .a-dropdown-prompt",
            "#sc-active-cart [data-action='quantity'] .a-dropdown-prompt",
            "#sc-active-cart [data-action='a-dropdown-button']",
            "#ewc-content .sc-action-quantity .a-dropdown-prompt",
            "#ewc-content [data-action='quantity'] .a-dropdown-prompt",
            "#quantity",
            "select[name='quantity']",
            "#ppd .a-dropdown-prompt",
            "#ppd [data-action='a-dropdown-button']",
            ".sc-action-quantity .a-dropdown-prompt",
            "[data-action='a-dropdown-button']",
        ]
        opened = False
        for selector in selectors:
            try:
                await page.locator(selector).first.click(timeout=1200, force=True)
                opened = True
                await page.wait_for_timeout(250)
                break
            except Exception:
                continue
        if not opened:
            return False

        option_selectors = [
            f".a-popover a#quantity_{option_index}",
            f".a-popover a[data-value*='\"{quantity}\"']",
            f".a-popover li:has-text('{quantity}')",
            f".a-popover a:has-text('{quantity}')",
            f"#quantity_{option_index}",
        ]
        for selector in option_selectors:
            try:
                await page.locator(selector).first.click(timeout=1600, force=True)
                await page.wait_for_timeout(500)
                return True
            except Exception:
                continue
        return bool(
            await page.evaluate(
                """
                (quantity) => {
                  const expected = String(quantity);
                  const visible = (el) => {
                    const rect = el.getBoundingClientRect();
                    const style = window.getComputedStyle(el);
                    return rect.width > 0
                      && rect.height > 0
                      && rect.right > 0
                      && rect.bottom > 0
                      && rect.left < window.innerWidth
                      && rect.top < window.innerHeight
                      && style.display !== "none"
                      && style.visibility !== "hidden";
                  };
                  const options = Array.from(document.querySelectorAll(".a-popover a, .a-popover li, [role='option'], a, li"))
                    .filter(visible)
                    .filter((element) => {
                      const text = (element.innerText || element.textContent || "").trim();
                      const value = element.getAttribute("data-value") || element.getAttribute("value") || "";
                      return text === expected || value.includes(`"${expected}"`) || value === expected;
                    });
                  if (!options.length) return false;
                  options[0].click();
                  return true;
                }
                """,
                quantity,
            )
        )

    async def _set_quantity_with_stepper(self, page: Page, quantity: int, timeout: int) -> bool:
        current = await self._read_quantity_hint(page)
        if current is None or current < 1:
            current = 1
        delta = quantity - current
        if delta == 0:
            return True
        direction = "increase" if delta > 0 else "decrease"
        for _ in range(abs(delta)):
            clicked = await self._click_quantity_stepper(page, direction, timeout)
            if not clicked:
                return False
            await page.wait_for_timeout(450)
        return True

    async def _read_quantity_hint(self, page: Page) -> int | None:
        value = await page.evaluate(
            """
            () => {
              const visible = (el) => {
                const rect = el.getBoundingClientRect();
                const style = window.getComputedStyle(el);
                return rect.width > 0
                  && rect.height > 0
                  && rect.right > 0
                  && rect.bottom > 0
                  && rect.left < window.innerWidth
                  && rect.top < window.innerHeight
                  && style.display !== "none"
                  && style.visibility !== "hidden";
              };
              const direct = document.querySelector(
                "#sc-active-cart select[name='quantity'], [data-name='Active Items'] select[name='quantity'], .sc-action-quantity select[name='quantity'], #quantity, select[name='quantity']"
              );
              if (direct && direct.value && /^\\d+$/.test(direct.value)) return Number(direct.value);
              const quantityElements = Array.from(document.querySelectorAll(".sc-action-quantity, [data-action='quantity'], input, select, span, div"))
                .filter(visible)
                .filter((element) => /quantity|qty/i.test(
                  `${element.getAttribute("aria-label") || ""} ${element.getAttribute("name") || ""} ${element.id || ""} ${element.className || ""}`
                ));
              for (const element of quantityElements) {
                const raw = (element.value || element.innerText || element.textContent || "").trim();
                const match = raw.match(/(?:Quantity is\\s*)?(\\d+)$/i) || raw.match(/^(\\d+)$/);
                if (match) return Number(match[1] || match[0]);
              }
              return null;
            }
            """
        )
        return int(value) if isinstance(value, (int, float)) else None

    async def _click_quantity_stepper(self, page: Page, direction: str, timeout: int) -> bool:
        if direction == "increase":
            candidates = [
                page.locator("#sc-active-cart [aria-label*='Increase quantity' i], #ewc-content [aria-label*='Increase quantity' i]"),
                page.locator("#sc-active-cart [data-action*='increment' i], #ewc-content [data-action*='increment' i]"),
                page.locator("[aria-label*='Increase quantity' i], [aria-label*='increment' i]"),
                page.locator("[data-action*='increment' i], [data-a-selector*='increment' i]"),
                page.get_by_role("button", name=re.compile(r"increase|increment|\+", re.I)),
                page.get_by_text(re.compile(r"^\+$")),
            ]
            js_pattern = r"increase|increment|plus|^\+$"
        else:
            candidates = [
                page.locator("#sc-active-cart [aria-label*='Decrease quantity' i], #ewc-content [aria-label*='Decrease quantity' i]"),
                page.locator("#sc-active-cart [data-action*='decrement' i], #ewc-content [data-action*='decrement' i]"),
                page.locator("[aria-label*='Decrease quantity' i], [aria-label*='decrement' i]"),
                page.locator("[data-action*='decrement' i], [data-a-selector*='decrement' i]"),
                page.get_by_role("button", name=re.compile(r"decrease|decrement|\-", re.I)),
                page.get_by_text(re.compile(r"^\-$")),
            ]
            js_pattern = r"decrease|decrement|minus|^\-$"

        control = await self._first_visible_optional(page, candidates, timeout_ms=1200)
        if control is not None:
            try:
                await control.click(timeout=timeout)
            except Exception:
                await control.click(timeout=timeout, force=True)
            return True

        return bool(
            await page.evaluate(
                """
                (pattern) => {
                  const matcher = new RegExp(pattern, "i");
                  const visible = (el) => {
                    const rect = el.getBoundingClientRect();
                    const style = window.getComputedStyle(el);
                    return rect.width > 0
                      && rect.height > 0
                      && rect.right > 0
                      && rect.bottom > 0
                      && rect.left < window.innerWidth
                      && rect.top < window.innerHeight
                      && style.display !== "none"
                      && style.visibility !== "hidden";
                  };
                  const roots = Array.from(document.querySelectorAll("#sc-active-cart, [data-name='Active Items'], #ewc-content, .sc-action-quantity"));
                  if (!roots.length) roots.push(document.body);
                  const element = roots.flatMap((root) => Array.from(root.querySelectorAll("button, input, a, span, div")))
                    .filter(visible)
                    .find((candidate) => matcher.test([
                      candidate.innerText,
                      candidate.textContent,
                      candidate.value,
                      candidate.getAttribute("aria-label"),
                      candidate.getAttribute("data-action"),
                      candidate.getAttribute("data-a-selector"),
                      candidate.className
                    ].filter(Boolean).join(" ")));
                  if (!element) return false;
                  element.click();
                  return true;
                }
                """,
                js_pattern,
            )
        )

    async def _verify_quantity(self, page: Page, quantity: int) -> bool:
        return bool(
            await page.evaluate(
                """
                (quantity) => {
                  const expected = String(quantity);
                  const visible = (el) => {
                    const rect = el.getBoundingClientRect();
                    const style = window.getComputedStyle(el);
                    return rect.width > 0
                      && rect.height > 0
                      && rect.right > 0
                      && rect.bottom > 0
                      && rect.left < window.innerWidth
                      && rect.top < window.innerHeight
                      && style.display !== "none"
                      && style.visibility !== "hidden";
                  };

                  const roots = Array.from(document.querySelectorAll(
                    "#sc-active-cart, [data-name='Active Items'], #ewc-content, #ppd, .sc-action-quantity, #quantity"
                  ));
                  if (!roots.length) roots.push(document.body);
                  for (const root of roots) {
                    const selects = Array.from(root.querySelectorAll("select[name='quantity'], #quantity"))
                      .filter((element) => element instanceof HTMLSelectElement || element.id === "quantity");
                    for (const select of selects) {
                      const selectedText = select.selectedOptions?.[0]?.textContent?.trim();
                      if (String(select.value) === expected || selectedText === expected) return true;
                    }

                    const selector = root === document.body
                      ? ".sc-action-quantity, [data-action='quantity'], .a-dropdown-prompt, [aria-label*='Quantity' i], [aria-label*='quantity' i]"
                      : ".sc-action-quantity, [data-action='quantity'], .a-dropdown-prompt, [aria-label*='Quantity' i], [aria-label*='quantity' i], span, div";
                    const candidates = Array.from(root.querySelectorAll(selector)).filter(visible);
                    for (const candidate of candidates) {
                      const label = candidate.getAttribute("aria-label") || "";
                      const text = (candidate.innerText || candidate.textContent || "").replace(/\\s+/g, " ").trim();
                      if (label.match(new RegExp(`quantity\\\\D+${expected}\\\\b`, "i"))) return true;
                      if (text === expected) return true;
                      if (text.match(new RegExp(`quantity is\\\\s*${expected}\\\\b`, "i"))) return true;
                    }
                  }
                  return false;
                }
                """,
                quantity,
            )
        )

    async def _resolve_add_to_cart(self, page: Page, timeout: int):
        try:
            return await resolve_locator(page, "add_to_cart_button", action="add_to_cart", timeout_ms=2200)
        except Exception:
            if await self._page_has_unavailable_cart_state(page):
                raise AssertionError(await self._cart_unavailable_message(page))
            try:
                product = await resolve_locator(page, "first_product", action="click", timeout_ms=2200)
                await product.click(timeout=timeout)
                await self._settle_page(page, timeout)
                return await resolve_locator(page, "add_to_cart_button", action="add_to_cart", timeout_ms=5000)
            except Exception as exc:
                if await self._page_has_unavailable_cart_state(page):
                    raise AssertionError(await self._cart_unavailable_message(page)) from exc
                raise

    async def _page_has_unavailable_cart_state(self, page: Page) -> bool:
        patterns = [
            "currently unavailable",
            "no featured offers available",
            "cannot be shipped",
            "out of stock",
            "choose a different delivery location",
        ]
        for text in patterns:
            try:
                await page.get_by_text(re.compile(re.escape(text), re.I)).first.wait_for(state="visible", timeout=500)
                return True
            except Exception:
                continue
        return False

    async def _cart_unavailable_message(self, page: Page) -> str:
        signals = [
            "No featured offers available",
            "This item cannot be shipped to your selected delivery location",
            "Currently unavailable",
            "Out of stock",
        ]
        found = []
        for signal in signals:
            try:
                locator = page.get_by_text(re.compile(re.escape(signal), re.I)).first
                await locator.wait_for(state="visible", timeout=500)
                found.append(signal)
            except Exception:
                continue
        suffix = "; ".join(found) if found else "No Add to Cart control was visible"
        return f"Add-to-cart is unavailable for this product: {suffix}"

    async def _confirm_cart_state(self, page: Page) -> None:
        candidates = [
            page.get_by_text(re.compile("added to cart|added to basket|cart", re.I)),
            page.get_by_role("link", name=re.compile("cart|basket|checkout", re.I)),
            page.get_by_role("button", name=re.compile("checkout|cart|basket", re.I)),
        ]
        for candidate in candidates:
            try:
                await candidate.first.wait_for(state="visible", timeout=2500)
                return
            except Exception:
                continue
        raise AssertionError("Add-to-cart click finished, but no visible cart or checkout confirmation was found")

    async def _click_visible_text_or_button(self, page: Page, label: str, timeout: int) -> None:
        escaped = re.escape(label)
        candidates = [
            page.get_by_role("button", name=re.compile(escaped, re.I)),
            page.get_by_role("link", name=re.compile(escaped, re.I)),
            page.get_by_text(re.compile(escaped, re.I)),
            page.locator(f"button:has-text('{label}')"),
        ]
        locator = await self._first_visible_optional(page, candidates, timeout_ms=2500)
        if locator is None:
            raise AssertionError(f"Could not find visible button or link labelled '{label}'")
        await locator.click(timeout=timeout)

    async def _signup(self, page: Page, value: Any, timeout: int) -> None:
        fields = value if isinstance(value, dict) else {}
        if not fields:
            raise ValueError("Signup requires explicitly provided fields")
        await self._click_if_visible(page, ["sign up", "signup", "create account", "register"], timeout_ms=1800)
        for key, field_value in fields.items():
            if field_value is None:
                continue
            locator = await resolve_locator(page, str(key), action="signup", timeout_ms=2500)
            await locator.fill(str(field_value), timeout=timeout)
        await self._click_if_visible(page, ["sign up", "create account", "register", "submit", "continue"], timeout_ms=2500)
        await self._settle_page(page, timeout)

    async def _click_if_visible(self, page: Page, labels: list[str], timeout_ms: int = 1500) -> bool:
        for label in labels:
            locator = await self._first_visible_optional(
                page,
                [
                    page.get_by_role("button", name=re.compile(re.escape(label), re.I)),
                    page.get_by_role("link", name=re.compile(re.escape(label), re.I)),
                    page.get_by_text(re.compile(re.escape(label), re.I)),
                ],
                timeout_ms=timeout_ms,
            )
            if locator:
                try:
                    await locator.click(timeout=timeout_ms)
                except Exception:
                    try:
                        await locator.click(timeout=timeout_ms, force=True)
                    except Exception:
                        continue
                await page.wait_for_timeout(250)
                return True
        return False

    async def _first_visible_optional(self, page: Page, candidates, timeout_ms: int = 1400):
        for candidate in candidates:
            try:
                locator = candidate.first
                await locator.wait_for(state="visible", timeout=timeout_ms)
                return locator
            except Exception:
                continue
        return None

    @staticmethod
    def _index_from_value(value: Any) -> int:
        if isinstance(value, dict):
            return int(value.get("index") or 1)
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
        return 1

    async def _apply_filter(self, page: Page, target: str | None, value: str, timeout: int) -> None:
        escaped = re.escape(value)
        if target == "price_filter" and value.isdigit():
            try:
                price_link = page.get_by_text(re.compile(f"under.*{escaped}|below.*{escaped}", re.I)).first
                await price_link.click(timeout=timeout)
                return
            except Exception:
                pass
        locator = await resolve_locator(page, value, action="filter_results", timeout_ms=2200)
        try:
            await locator.check(timeout=timeout)
        except Exception:
            await locator.click(timeout=timeout)

    async def _settle_page(self, page: Page, timeout: int) -> None:
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=min(timeout, 7000))
        except Exception:
            pass
        try:
            await page.wait_for_load_state("networkidle", timeout=min(timeout, 5000))
        except Exception:
            pass
        await page.wait_for_timeout(450)

    async def _handle_common_interstitials(self, page: Page) -> None:
        """Handle non-auth public gates that block the page, without bypassing security."""

        candidates = [
            page.get_by_role("button", name=re.compile("continue shopping|continue", re.I)),
            page.get_by_text(re.compile("continue shopping", re.I)),
        ]
        for candidate in candidates:
            try:
                locator = candidate.first
                await locator.wait_for(state="visible", timeout=700)
                await locator.click(timeout=1500)
                await self._settle_page(page, 5000)
                return
            except Exception:
                continue

    async def _with_page_evidence(self, page: Page, message: str) -> str:
        try:
            title = await page.title()
        except Exception:
            title = ""
        url = page.url
        details = []
        if title:
            details.append(f"title='{title[:90]}'")
        if url:
            details.append(f"url={url[:180]}")
        return f"{message} | Evidence: {'; '.join(details)}" if details else message

    @staticmethod
    def _is_amazon_page(page: Page) -> bool:
        return "amazon." in page.url.lower()

    @staticmethod
    def _sort_value(value: str) -> str:
        normalized = value.lower().replace("-", "_").replace(" ", "_")
        mapping = {
            "price_low_to_high": "price-asc-rank",
            "low_to_high": "price-asc-rank",
            "lowest": "price-asc-rank",
            "price_high_to_low": "price-desc-rank",
            "high_to_low": "price-desc-rank",
            "highest": "price-desc-rank",
            "customer_review": "review-rank",
            "reviews": "review-rank",
            "newest": "date-desc-rank",
            "featured": "relevanceblender",
        }
        return mapping.get(normalized, value)

    @staticmethod
    def _sort_label(value: str) -> str:
        normalized = value.lower().replace("-", "_").replace(" ", "_")
        if "low" in normalized:
            return "Price: Low to High"
        if "high" in normalized:
            return "Price: High to Low"
        if "review" in normalized:
            return "Avg. Customer Review"
        if "new" in normalized:
            return "Newest Arrivals"
        return "Featured"

    async def _login(self, page: Page, value: Any, timeout: int) -> None:
        credentials = value if isinstance(value, dict) else {}
        username = credentials.get("username") or credentials.get("email")
        password = credentials.get("password")
        if not username or not password:
            raise ValueError("Login requires username/email and password in the prompt or a saved session")

        user_locator = await resolve_locator(page, "username", action="type")
        await user_locator.fill(str(username), timeout=timeout)
        password_locator = await resolve_locator(page, "password", action="type")
        await password_locator.fill(str(password), timeout=timeout)
        button = await resolve_locator(page, "login_button", action="click")
        await button.click(timeout=timeout)
        await page.wait_for_load_state("domcontentloaded", timeout=timeout)

    async def _save_storage_state(self, context: BrowserContext, path: str) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        await context.storage_state(path=str(target))

    async def _capture_failure(self, page: Page, run_id: str, index: int) -> str | None:
        try:
            return await self._screenshot(page, run_id, index, "failure")
        except Exception:
            return None

    async def _screenshot(self, page: Page, run_id: str, index: int, label: str) -> str:
        filename = f"{run_id}-step-{index}-{label}.png"
        path = settings.SCREENSHOTS_DIR / filename
        await page.screenshot(path=str(path), full_page=True)
        return str(path)

    @staticmethod
    def _normalize_url(value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("open_url requires a URL")
        if value.lower().startswith(("http://", "https://")):
            return value
        return f"https://{value}"
