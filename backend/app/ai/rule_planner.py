import re

from app.core import amazon
from app.schemas.test import TestStep


ORDINALS = {
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
    "sixth": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
}


def build_rule_based_plan(prompt: str, base_url: str | None, workflow_context: str | None = None) -> list[TestStep]:
    """Deterministic fallback for common workflows when cloud LLMs are busy.

    This is not a local LLM. It is a small rule planner that preserves low-cost
    availability for Amazon search, storefront, and cart workflows.
    """

    verification = re.search(r"(?:^|[,;]|\b(?:and|then)\b)\s*verify\s+(.+)", prompt, re.I)
    assertion = verification[1].strip() if verification else ""
    verify_checkout = re.fullmatch(r"checkout(?:\s+button)?(?:\s+(?:exists|is visible))?[.!?]?", assertion, re.I)
    verify_text = re.fullmatch(r"""text\s+(["'])(.+?)\1[.!?]?""", assertion, re.I)
    if verification:
        prompt = prompt[:verification.start()]
    text = prompt.lower()
    context = (workflow_context or "").lower()
    steps: list[dict] = []
    needs_login = re.search(r"(?:^|[,;]|\b(?:and|then)\b)\s*(?:log\s*in|sign\s*in)\b", text)
    if needs_login or (verification and not (verify_checkout or verify_text)):
        return []

    site_url = _site_url(prompt, base_url, context)
    search_term = _search_term(prompt)
    if search_term is None and base_url in {None, amazon.DEFAULT_URL}:
        search_term = _search_term(workflow_context)

    if site_url:
        steps.append({"action": "open_url", "value": site_url})
    if search_term and _needs_search_context(text):
        steps.append({"action": "search", "target": "searchbox", "value": search_term})

    if "sort" in text or "low to high" in text or "high to low" in text:
        steps.append({"action": "sort_results", "target": "sort_dropdown", "value": _sort_value(text)})
        steps.append({"action": "screenshot", "target": "sorted_results", "value": "Sorted results evidence"})

    filter_value = _filter_value(prompt)
    if filter_value:
        steps.append({"action": "filter_results", "target": filter_value["target"], "value": filter_value["value"]})
        steps.append({"action": "screenshot", "target": "filtered_results", "value": "Filtered results evidence"})

    product_index = _product_index(text)
    if product_index and any(word in text for word in ["product", "cart", "buy"]):
        steps.append({"action": "open_product", "target": "product_result", "value": {"index": product_index}})

    quantity = _quantity(text)

    if "buy now" in text or re.search(r"\bbuy\b", text):
        if quantity:
            steps.append({"action": "set_quantity", "target": "quantity", "value": quantity})
        steps.append({"action": "buy_now", "target": "buy_now_button"})
        steps.append({"action": "verify_url", "value": "checkout"})
    elif "add" in text and "cart" in text:
        if not product_index:
            steps.append({"action": "open_product", "target": "product_result", "value": {"index": 1}})
        if quantity:
            steps.append({"action": "set_quantity", "target": "quantity", "value": quantity})
        steps.append({"action": "add_to_cart", "target": "add_to_cart_button"})
        steps.append({"action": "verify_element", "target": "checkout_button"})
        steps.append({"action": "screenshot", "target": "cart_confirmation", "value": "Cart confirmation evidence"})

    button_text = _button_text(prompt)
    if button_text:
        steps.append({"action": "click_button", "value": button_text})

    if verify_checkout and not any(step.get("target") == "checkout_button" for step in steps):
        steps.append({"action": "verify_element", "target": "checkout_button"})
    if verify_text:
        steps.append({"action": "verify_text", "value": verify_text[2]})

    if not steps and base_url:
        steps.append({"action": "open_url", "value": base_url})

    return [TestStep.model_validate(step) for step in steps]


def _site_url(prompt: str, base_url: str | None, context: str) -> str | None:
    if base_url:
        return base_url
    url_match = re.search(r"https?://[^\s,]+", prompt, re.I)
    if url_match:
        return url_match.group(0)
    text = prompt.lower()
    if "amazon" in text or "amazon" in context:
        return amazon.DEFAULT_URL
    return None


def _needs_search_context(text: str) -> bool:
    return any(word in text for word in ["search", "product", "cart", "sort", "filter", "buy"])


def _search_term(prompt: str | None) -> str | None:
    if not prompt:
        return None
    patterns = [
        r"search(?: on)? amazon(?:\.in|\.com)? for ([^,.]+)",
        r"search(?: for)? ([^,.]+)",
        r"find ([^,.]+)",
        r"look for ([^,.]+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, prompt, re.IGNORECASE)
        if match:
            value = match.group(1).strip()
            value = re.sub(r"\b(and|then|sort|filter|add|verify|open|buy)\b.*$", "", value, flags=re.IGNORECASE).strip()
            if value:
                return value
    if "iphone 16" in prompt.lower():
        return "iPhone 16"
    return None


def _product_index(text: str) -> int | None:
    for word, number in ORDINALS.items():
        if f"{word} product" in text:
            return number
    match = re.search(r"\b(\d+)(?:st|nd|rd|th)?\s+product\b", text)
    if match:
        return max(1, int(match.group(1)))
    if "product" in text:
        return 1
    return None


def _quantity(text: str) -> int | None:
    patterns = [
        r"\bquantity\s+(\d+)\b",
        r"\bquantity\s+(?:to|as|of)\s+(\d+)\b",
        r"\bqty\s+(\d+)\b",
        r"\bqty\s+(?:to|as|of)\s+(\d+)\b",
        r"\b(\d+)\s+(?:items|pieces|pcs|units)\b",
        r"\badd\s+(\d+)\s+(?:of|items|pieces|pcs|units)\b",
        r"\badd\s+(\d+)\b",
        r"\bset\s+(?:quantity|qty)\s+(?:to|as)?\s*(\d+)\b",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            value = int(match.group(1))
            if 1 <= value <= 30:
                return value
    return None


def _sort_value(text: str) -> str:
    if "high to low" in text or "highest" in text or "descending" in text:
        return "price_high_to_low"
    if "low to high" in text or "lowest" in text or "ascending" in text:
        return "price_low_to_high"
    if "review" in text or "rating" in text:
        return "customer_review"
    if "new" in text:
        return "newest"
    return "featured"


def _filter_value(prompt: str) -> dict[str, str] | None:
    text = prompt.lower()
    brand_match = re.search(r"(?:brand|by|from)\s+([a-z0-9][a-z0-9 &-]+)", prompt, re.IGNORECASE)
    if "apple" in text and "filter" in text:
        return {"target": "brand_filter", "value": "Apple"}
    if brand_match and "filter" in text:
        return {"target": "brand_filter", "value": brand_match.group(1).strip()}
    price_match = re.search(r"(under|below|less than)\s+(?:rs\.?|inr|₹|\$)?\s*([0-9,]+)", prompt, re.IGNORECASE)
    if price_match:
        return {"target": "price_filter", "value": price_match.group(2).replace(",", "")}
    if "4 star" in text or "four star" in text:
        return {"target": "rating_filter", "value": "4 Stars"}
    return None


def _button_text(prompt: str) -> str | None:
    match = re.search(r"click (?:the )?(.+?) button", prompt, re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return None
