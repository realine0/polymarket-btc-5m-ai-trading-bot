"""
AI API client for the Polymarket BTC 5M Trading Bot.

Handles communication with the custom OpenAI-compatible AI endpoint.
Includes retry logic for transient failures.
"""

import asyncio
import httpx
import logging
from typing import Optional
from datetime import datetime

from .constants import (
    DEFAULT_AI_MODEL,
    DEFAULT_AI_TIMEOUT,
    API_RETRY_INITIAL_DELAY,
    API_RETRY_MAX_DELAY,
    API_RETRY_MAX_ATTEMPTS,
    RETRYABLE_HTTP_CODES,
)


logger = logging.getLogger(__name__)


class AIClient:
    """
    Client for communicating with AI model via OpenAI-compatible API.
    
    Configuration:
    - base_url: Custom AI endpoint URL (NOT openai.com)
    - api_key: API key for authentication
    - model: Model identifier (default: gpt-4.1-nano-2025-04-14)
    - timeout: Request timeout in seconds (default: 5)
    """
    
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str = DEFAULT_AI_MODEL,
        timeout: float = DEFAULT_AI_TIMEOUT,
    ):
        """
        Initialize AI client.
        
        Args:
            base_url: Base URL for AI API (e.g., "https://api.example.com")
            api_key: API key for authentication
            model: Model identifier
            timeout: Request timeout in seconds
        """
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        
        # HTTP client with timeout
        self.client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
        )
        
        logger.info(f"AI client initialized: base_url={base_url}, model={model}, timeout={timeout}s")
    
    async def chat_completion(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.3,
        max_tokens: int = 1024,
        top_p: float = 0.9,
        use_json_mode: bool = True,
    ) -> tuple[Optional[str], float]:
        """
        Send a chat completion request to the AI API with retry logic.

        Args:
            system_prompt: System prompt defining AI role and constraints
            user_prompt: User prompt with current market data
            temperature: Sampling temperature (0.0 to 1.0)
            max_tokens: Maximum tokens in response
            top_p: Nucleus sampling parameter
            use_json_mode: Request JSON response format (if supported)

        Returns:
            Tuple of (response_text, response_time_ms)
            Returns (None, 0.0) on failure after all retries
        """
        start_time = datetime.now()

        # Build request payload
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "top_p": top_p,
        }

        # Add response_format if JSON mode is enabled
        if use_json_mode:
            payload["response_format"] = {"type": "json_object"}

        # Retry loop for transient failures
        for attempt in range(API_RETRY_MAX_ATTEMPTS):
            try:
                logger.debug(f"Sending AI request: model={self.model}, temperature={temperature}, attempt={attempt + 1}")

                response = await self.client.post(
                    "/v1/chat/completions",
                    json=payload,
                )

                # Calculate response time
                elapsed = (datetime.now() - start_time).total_seconds() * 1000  # milliseconds

                # Check for HTTP errors
                if response.status_code != 200:
                    # Check if this is a retryable error
                    if response.status_code in RETRYABLE_HTTP_CODES and attempt < API_RETRY_MAX_ATTEMPTS - 1:
                        delay = self._calculate_backoff(attempt)
                        logger.warning(
                            f"AI API returned retryable status {response.status_code}, "
                            f"retrying in {delay:.1f}s..."
                        )
                        await asyncio.sleep(delay)
                        continue

                    logger.error(f"AI API returned status {response.status_code}: {response.text}")
                    return None, elapsed

                # Parse response
                response_data = response.json()

                # Extract content from response
                choices = response_data.get("choices", [])
                if not choices:
                    logger.error("AI API response missing 'choices' field")
                    return None, elapsed

                content = choices[0].get("message", {}).get("content", "")
                if not content:
                    logger.error("AI API response missing content")
                    return None, elapsed

                logger.debug(f"AI response received in {elapsed:.1f}ms")
                return content, elapsed

            except httpx.TimeoutException:
                elapsed = (datetime.now() - start_time).total_seconds() * 1000
                if attempt < API_RETRY_MAX_ATTEMPTS - 1:
                    delay = self._calculate_backoff(attempt)
                    logger.warning(f"AI request timeout after {elapsed:.1f}ms, retrying in {delay:.1f}s...")
                    await asyncio.sleep(delay)
                    continue

                logger.error(f"AI request timeout after {elapsed:.1f}ms and {attempt + 1} attempts")
                return None, elapsed

            except httpx.RequestError as e:
                elapsed = (datetime.now() - start_time).total_seconds() * 1000
                if attempt < API_RETRY_MAX_ATTEMPTS - 1:
                    delay = self._calculate_backoff(attempt)
                    logger.warning(f"AI request failed: {e}, retrying in {delay:.1f}s...")
                    await asyncio.sleep(delay)
                    continue

                logger.error(f"AI request failed after {attempt + 1} attempts: {e}")
                return None, elapsed

            except Exception as e:
                elapsed = (datetime.now() - start_time).total_seconds() * 1000
                logger.error(f"Unexpected error in AI request: {e}")
                return None, elapsed

        # All retries exhausted
        elapsed = (datetime.now() - start_time).total_seconds() * 1000
        logger.error(f"AI request failed after {API_RETRY_MAX_ATTEMPTS} attempts")
        return None, elapsed

    def _calculate_backoff(self, attempt: int) -> float:
        """
        Calculate exponential backoff delay for retries.

        Args:
            attempt: Current attempt number (0-based)

        Returns:
            Delay in seconds
        """
        import math
        return min(API_RETRY_INITIAL_DELAY * (2 ** attempt), API_RETRY_MAX_DELAY)
    
    async def close(self):
        """Close the HTTP client."""
        await self.client.aclose()
        logger.debug("AI client closed")
    
    def is_available(self) -> bool:
        """
        Check if AI client is configured and ready.
        
        Returns:
            True if base_url and api_key are set
        """
        return bool(self.base_url and self.api_key)
