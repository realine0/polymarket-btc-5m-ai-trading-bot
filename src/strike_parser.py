"""
Strike price parser for BTC 5-minute session markets.

Extracts BTC strike price from Gamma API market data using multiple
fallback sources and robust validation.

IMPORTANT: Polymarket BTC 5m markets use the EXACT Chainlink price at 
session start timestamp (e.g., 15:15:00.000 UTC). The bot may discover
sessions 2-10 seconds late, so the current Chainlink price will differ
from the actual strike price. This module parses the true strike from
market metadata.
"""

import re
import logging
import httpx
from typing import Optional

from .gamma_api import GammaMarket


logger = logging.getLogger("polymarket_btc_bot.strike_parser")

# BTC price range for validation (sanity check)
MIN_VALID_BTC_PRICE = 10000.0
MAX_VALID_BTC_PRICE = 500000.0

# Maximum percentage difference between strike and current BTC price
MAX_STRIKE_DEVIATION_PCT = 5.0


def parse_strike_price(market: GammaMarket, current_btc_price: Optional[float] = None) -> Optional[float]:
    """
    Extract BTC strike price from market data using priority-based fallback.

    Tries multiple sources in priority order:
    1. groupItemThreshold (most likely numeric)
    2. line field (numeric)
    3. outcome_prices (from CLOB)
    4. groupItemTitle (text like "Above $67,000")
    5. question field (full question text)
    6. description field

    Args:
        market: GammaMarket object
        current_btc_price: Current BTC price for validation (optional)

    Returns:
        Strike price as float, or None if unparseable
    """
    # Priority 1: groupItemThreshold
    strike = _parse_threshold(market.group_item_threshold)
    if strike is not None:
        return _validate_and_return(strike, market, current_btc_price, "groupItemThreshold")

    # Priority 2: line field
    if market.line is not None:
        try:
            strike = float(market.line)
            if _is_valid_btc_price(strike):
                return _validate_and_return(strike, market, current_btc_price, "line")
        except (ValueError, TypeError):
            pass

    # Priority 3: outcome_prices (from CLOB API, very reliable)
    if market.outcome_prices:
        strike = _parse_outcome_prices(market.outcome_prices)
        if strike is not None:
            return _validate_and_return(strike, market, current_btc_price, "outcome_prices")

    # Priority 4: groupItemTitle
    strike = _extract_dollar_amount(market.group_item_title or "")
    if strike is not None:
        return _validate_and_return(strike, market, current_btc_price, "groupItemTitle")

    # Priority 5: question field - look for "X or higher" pattern
    strike = _parse_question_threshold(market.question or "")
    if strike is not None:
        return _validate_and_return(strike, market, current_btc_price, "question")

    # Priority 6: description field
    strike = _extract_dollar_amount(market.description or "")
    if strike is not None:
        return _validate_and_return(strike, market, current_btc_price, "description")

    logger.error(
        f"Could not parse strike price for market {market.condition_id}. "
        f"Tried all sources."
    )
    logger.debug(f"Market data for debugging: question='{market.question[:100] if market.question else 'N/A'}...', "
                f"groupItemTitle='{market.group_item_title}', "
                f"line={market.line}, "
                f"groupItemThreshold={market.group_item_threshold}, "
                f"outcome_prices={market.outcome_prices}")
    
    return None


def _parse_outcome_prices(outcome_prices: Optional[list[str]]) -> Optional[float]:
    """
    Parse strike price from outcome_prices array.
    
    The outcome_prices array typically contains the prices at session start.
    For binary markets, it may be ["0.5", "0.5"] or similar.
    But the actual strike price might be encoded differently.
    
    Args:
        outcome_prices: List of outcome price strings
    
    Returns:
        Strike price if found, None otherwise
    """
    if not outcome_prices or len(outcome_prices) < 2:
        return None
    
    # The outcome_prices might contain the strike price encoded
    # Format varies - try to extract any dollar amounts
    for price_str in outcome_prices:
        if not price_str:
            continue
        
        # Try to extract dollar amount
        amount = _extract_dollar_amount(price_str)
        if amount and _is_valid_btc_price(amount):
            return amount
    
    return None


def _parse_question_threshold(question: str) -> Optional[float]:
    """
    Parse strike price from question text.
    
    Looks for patterns like:
    - "X or higher"
    - "above X"
    - "greater than X"
    - "X USD"
    
    Args:
        question: Question text
    
    Returns:
        Strike price if found, None otherwise
    """
    if not question:
        return None
    
    # Pattern: "X or higher", "X or lower", "above X", "below X"
    patterns = [
        r'(\$?[\d,]+\.?\d*)\s*or\s*higher',
        r'(\$?[\d,]+\.?\d*)\s*or\s*lower',
        r'above\s+(\$?[\d,]+\.?\d*)',
        r'below\s+(\$?[\d,]+\.?\d*)',
        r'greater\s+than\s+(\$?[\d,]+\.?\d*)',
        r'less\s+than\s+(\$?[\d,]+\.?\d*)',
        r'exceeds\s+(\$?[\d,]+\.?\d*)',
        r'drops?\s+below\s+(\$?[\d,]+\.?\d*)',
    ]
    
    for pattern in patterns:
        match = re.search(pattern, question, re.IGNORECASE)
        if match:
            try:
                amount_str = match.group(1)
                amount_str = amount_str.replace("$", "").replace(",", "").strip()
                value = float(amount_str)
                if _is_valid_btc_price(value):
                    return value
            except (ValueError, AttributeError):
                continue
    
    return None


def _parse_threshold(threshold: Optional[str]) -> Optional[float]:
    """
    Parse groupItemThreshold field.

    May contain numeric value as string, potentially with commas.
    """
    if not threshold:
        return None

    try:
        # Remove commas and convert to float
        cleaned = str(threshold).replace(",", "").replace("$", "").strip()
        value = float(cleaned)
        if _is_valid_btc_price(value):
            return value
    except (ValueError, TypeError, AttributeError):
        pass

    return None


def _extract_dollar_amount(text: str) -> Optional[float]:
    """
    Extract dollar amount from text using regex.

    Handles formats like:
    - "$67,000"
    - "$67,234.50"
    - "67234.50"
    """
    if not text:
        return None

    # Match dollar amounts (with optional $, commas, and decimal)
    patterns = [
        r'\$[\d,]+\.?\d*',  # $67,000 or $67,234.50
        r'USD\s*[\d,]+\.?\d*',  # USD 67,000
        r'[\d,]+\.?\d*\s*USD',  # 67,000 USD
    ]

    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            try:
                # Extract digits, decimal point, remove commas
                amount_str = match.group(0)
                amount_str = re.sub(r'[^\d.]', '', amount_str)
                value = float(amount_str)
                if _is_valid_btc_price(value):
                    return value
            except (ValueError, AttributeError):
                continue

    return None


def _is_valid_btc_price(price: float) -> bool:
    """
    Validate that a price is within reasonable BTC range.

    Args:
        price: Price to validate

    Returns:
        True if price is valid for BTC
    """
    return MIN_VALID_BTC_PRICE <= price <= MAX_VALID_BTC_PRICE


def _validate_and_return(
    strike: float,
    market: GammaMarket,
    current_btc_price: Optional[float],
    source: str,
) -> Optional[float]:
    """
    Validate strike price and return it if valid.

    Performs additional validation if current BTC price is available.

    Args:
        strike: Parsed strike price
        market: GammaMarket for context
        current_btc_price: Current BTC price for proximity validation
        source: Source of the strike price (for logging)

    Returns:
        Strike price if valid, None if validation fails
    """
    # Basic range validation
    if not _is_valid_btc_price(strike):
        logger.warning(
            f"Strike price ${strike:,.2f} from '{source}' is outside valid BTC range. "
            f"Market: {market.condition_id}"
        )
        return None

    # Proximity validation if we have current BTC price
    if current_btc_price is not None:
        deviation_pct = abs(strike - current_btc_price) / current_btc_price * 100

        if deviation_pct > MAX_STRIKE_DEVIATION_PCT:
            logger.warning(
                f"Strike price ${strike:,.2f} from '{source}' deviates "
                f"{deviation_pct:.1f}% from current BTC price ${current_btc_price:,.2f}. "
                f"This may indicate a parsing error. Market: {market.condition_id}"
            )
            # Still return it - may be legitimate
        else:
            logger.debug(
                f"Strike price ${strike:,.2f} from '{source}' "
                f"({deviation_pct:.1f}% from current BTC ${current_btc_price:,.2f})"
            )
    else:
        logger.debug(f"Strike price ${strike:,.2f} from '{source}'")

    return strike


def format_strike_price(strike: float) -> str:
    """
    Format strike price for display.

    Args:
        strike: Strike price

    Returns:
        Formatted string like "$67,234.50"
    """
    return f"${strike:,.2f}"


async def fetch_strike_from_clob(condition_id: str, clob_host: str = "https://clob.polymarket.com") -> Optional[float]:
    """
    Fetch strike price from CLOB API.
    
    The CLOB API often has more detailed market information including
    the actual Chainlink price used as the strike.
    
    Args:
        condition_id: Market condition ID
        clob_host: CLOB API host
    
    Returns:
        Strike price if found, None otherwise
    """
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            # Fetch market from CLOB
            url = f"{clob_host}/markets"
            response = await client.get(url, params={"condition_id": condition_id})
            response.raise_for_status()
            data = response.json()
            
            if isinstance(data, list) and len(data) > 0:
                market_data = data[0]
            elif isinstance(data, dict):
                market_data = data.get("data", [{}])[0] if data.get("data") else {}
            else:
                return None
            
            # Try to extract strike from various fields
            # Priority 1: question field with "X or higher" pattern
            question = market_data.get("question", "")
            if question:
                strike = _parse_question_threshold(question)
                if strike:
                    logger.info(f"Found strike from CLOB question: ${strike:,.2f}")
                    return strike
            
            # Priority 2: market_group_description
            description = market_data.get("market_group_description", "")
            if description:
                strike = _extract_dollar_amount(description)
                if strike:
                    logger.info(f"Found strike from CLOB description: ${strike:,.2f}")
                    return strike
            
            # Priority 3: outcomes array
            outcomes = market_data.get("outcomes", [])
            if outcomes:
                for outcome in outcomes:
                    outcome_str = str(outcome)
                    strike = _extract_dollar_amount(outcome_str)
                    if strike and _is_valid_btc_price(strike):
                        logger.info(f"Found strike from CLOB outcomes: ${strike:,.2f}")
                        return strike
            
            # Priority 4: tokens array
            tokens = market_data.get("tokens", [])
            if tokens:
                for token in tokens:
                    token_id = token.get("token_id", "")
                    outcome = token.get("outcome", "").lower()
                    # Skip if not UP token
                    if outcome not in ("up", "yes"):
                        continue
                    # Try to get price from token
                    price = token.get("price")
                    if price and _is_valid_btc_price(price):
                        logger.info(f"Found strike from CLOB token: ${price:,.2f}")
                        return price
            
            logger.debug(f"Could not find strike in CLOB response for {condition_id[:16]}...")
            return None
            
    except Exception as e:
        logger.warning(f"Error fetching strike from CLOB: {e}")
        return None
