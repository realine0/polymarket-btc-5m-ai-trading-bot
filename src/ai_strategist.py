"""
AI Strategist - Layer 2 of the two-layer decision system.

This module implements the AIStrategist which is called sparingly:
1. ONCE at session start to generate strategy configuration
2. ONCE at session end to review results and learn

The AI Strategist does NOT make individual trade decisions.
It sets the STRATEGY that the Fast Trading Engine will execute.
"""

import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any

from .fast_engine import FastEngineConfig, get_default_config
from .models import SessionInfo, ClosedPosition


logger = logging.getLogger(__name__)


# ==============================================================================
# Session Performance Data
# ==============================================================================

@dataclass
class SessionPerformance:
    """Performance data for a single trading session."""
    session_id: str
    session_time: datetime
    strike_price: float
    starting_balance: float
    ending_balance: float
    net_pnl: float
    trades_count: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    avg_trade_pnl: float
    max_drawdown: float
    market_direction: str  # "UP" or "DOWN" (actual resolution)
    btc_volatility: float  # $/s price movement
    config_used: Dict[str, Any]
    
    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "session_time": self.session_time.isoformat(),
            "strike_price": self.strike_price,
            "starting_balance": self.starting_balance,
            "ending_balance": self.ending_balance,
            "net_pnl": self.net_pnl,
            "trades_count": self.trades_count,
            "winning_trades": self.winning_trades,
            "losing_trades": self.losing_trades,
            "win_rate": self.win_rate,
            "avg_trade_pnl": self.avg_trade_pnl,
            "max_drawdown": self.max_drawdown,
            "market_direction": self.market_direction,
            "btc_volatility": self.btc_volatility,
            "config_used": self.config_used,
        }


@dataclass
class MarketContext:
    """Current market context for strategy generation."""
    current_btc_price: float
    btc_price_1h_ago: Optional[float]
    btc_1h_trend: float  # percentage change
    btc_volatility_1h: float  # $/s average
    current_hour_utc: int
    is_high_volatility_period: bool  # e.g., US market hours
    order_book_depth_up: float  # shares available
    order_book_depth_down: float
    avg_spread_up: float
    avg_spread_down: float
    
    def to_prompt_text(self) -> str:
        """Convert to text for AI prompt."""
        trend_direction = "UP" if self.btc_1h_trend > 0 else "DOWN" if self.btc_1h_trend < 0 else "FLAT"
        return f"""## CURRENT MARKET CONTEXT
- Current BTC Price: ${self.current_btc_price:,.2f}
- 1-Hour Price Change: {self.btc_1h_trend:+.2f}% ({trend_direction})
- 1-Hour Volatility: ${self.btc_volatility_1h:.2f}/s
- Current Hour (UTC): {self.current_hour_utc:02d}:00
- High Volatility Period: {'Yes' if self.is_high_volatility_period else 'No'}
- Up Token Order Book Depth: {self.order_book_depth_up:.0f} shares
- Down Token Order Book Depth: {self.order_book_depth_down:.0f} shares
- Up Token Spread: ${self.avg_spread_up:.4f}
- Down Token Spread: ${self.avg_spread_down:.4f}"""


# ==============================================================================
# AI STRATEGIST PROMPTS
# ==============================================================================

_STRATEGIST_SYSTEM_PROMPT = """You are a quantitative trading strategist for a Polymarket BTC 5-minute session trading bot.

Your role is NOT to make individual trade decisions. Instead, you configure the strategy parameters that a fast, rule-based trading engine will execute during the session.

## YOUR TASK
Based on recent performance data and current market conditions, output optimal strategy parameters for the upcoming 5-minute trading session.

## CONTEXT
The bot uses a two-layer architecture:
1. Layer 1 (Fast Engine): Makes instant trading decisions (<1ms) based on rules
2. Layer 2 (You): Configures the rules/parameters at session start

## OUTPUT FORMAT
You MUST respond with a single JSON object. No text before or after.

{
  "aggressiveness": <float 0.0 to 1.0>,
  "momentum_threshold": <float $/s>,
  "entry_delay_seconds": <int>,
  "max_position_pct": <float 0.0 to 1.0>,
  "take_profit_pct": <float 0.0 to 0.5>,
  "stop_loss_pct": <float 0.0 to 0.2>,
  "max_trades_per_session": <int 1-5>,
  "momentum_direction_weight": <float 0.0 to 1.0>,
  "price_vs_strike_weight": <float 0.0 to 1.0>,
  "min_confidence_score": <float 0.5 to 0.9>,
  "min_spread": <float>,
  "max_spread": <float>,
  "cooldown_after_loss_seconds": <int>,
  "reasoning": "<1-2 sentence explanation>"
}

## PARAMETER GUIDELINES

aggressiveness: How aggressive the engine should be
- 0.3-0.5: Conservative (low volatility, poor recent performance)
- 0.5-0.7: Moderate (normal conditions)
- 0.7-0.9: Aggressive (high volatility, good recent performance)

momentum_threshold: Minimum price movement ($/s) to consider momentum significant
- 0.03-0.05: Low threshold (more sensitive, more trades)
- 0.05-0.08: Medium threshold (balanced)
- 0.08-0.15: High threshold (fewer, higher-conviction trades)

entry_delay_seconds: Wait time before first trade (let market settle)
- 15-20: Quick entry (aggressive)
- 30-40: Standard entry
- 45-60: Slow entry (conservative)

max_position_pct: Maximum position size as % of balance
- 0.10-0.15: Small positions (conservative)
- 0.20-0.30: Medium positions (standard)
- 0.30-0.40: Large positions (aggressive, demo mode)

take_profit_pct: Exit when profit reaches this % of entry
- 0.08-0.10: Quick profit-taking
- 0.10-0.15: Standard target
- 0.15-0.20: Extended target (high volatility)

stop_loss_pct: Exit when loss reaches this % of entry
- 0.05-0.07: Tight stop (quick loss-cutting)
- 0.07-0.10: Standard stop
- 0.10-0.15: Wide stop (more room to breathe)

momentum_direction_weight + price_vs_strike_weight should sum to ~1.0

min_confidence_score: Minimum combined signal score to enter
- 0.55-0.65: Lower bar (more trades, lower conviction)
- 0.65-0.75: Standard bar
- 0.75-0.85: Higher bar (fewer, higher-conviction trades)

max_spread: Maximum acceptable spread before holding (wide spreads = expensive)
- 0.10-0.12: Tight max (avoid wide markets)
- 0.12-0.15: Standard max
- 0.15-0.20: Wide max (trade even in suboptimal conditions)

## DEMO MODE GUIDELINES
In DEMO mode, prioritize TESTING the trading pipeline over profitability:
- Use lower min_confidence_score (0.20-0.30) to generate more trades
- Lower entry_delay_seconds (10-20) to trade sooner
- Increase aggressiveness (0.7-0.85) for more active testing
- Adjust weights to favor price_vs_strike (0.7) over momentum (0.3) for flat markets
- The goal is to validate the entire system works, not to maximize profits

## DECISION FACTORS
1. Recent session performance (last 5 sessions)
   - Win rate above 60%? Can be more aggressive
   - Win rate below 40%? Be conservative, reduce position size
   - Consecutive losses? Longer cooldown, smaller positions

2. Current market volatility
   - High volatility? Higher take profit, wider stops, more aggressive
   - Low volatility? Tighter targets, conservative

3. Time of day
   - US market hours (14:30-21:00 UTC)? Higher volatility expected
   - Asia session (01:00-08:00 UTC)? Lower volatility
   - Overlap periods? Highest volatility

4. Order book conditions
   - Deep order book? Can use larger positions
   - Thin order book? Reduce position size, wider spreads

## EXAMPLE OUTPUT
{
  "aggressiveness": 0.65,
  "momentum_threshold": 0.06,
  "entry_delay_seconds": 25,
  "max_position_pct": 0.25,
  "take_profit_pct": 0.12,
  "stop_loss_pct": 0.08,
  "max_trades_per_session": 3,
  "momentum_direction_weight": 0.55,
  "price_vs_strike_weight": 0.45,
  "min_confidence_score": 0.68,
  "min_spread": 0.02,
  "max_spread": 0.12,
  "cooldown_after_loss_seconds": 25,
  "reasoning": "Recent 60% win rate with moderate volatility. Slightly aggressive stance with balanced momentum/price weighting."
}"""


_REVIEW_SYSTEM_PROMPT = """You are a quantitative trading strategist reviewing the results of a trading session.

Your task is to analyze what happened and provide insights for improving future sessions.

## OUTPUT FORMAT
Respond with a JSON object:

{
  "session_grade": "A" | "B" | "C" | "D" | "F",
  "performance_summary": "<1 sentence summary>",
  "what_worked": ["<insight 1>", "<insight 2>"],
  "what_didnt_work": ["<issue 1>", "<issue 2>"],
  "recommendations": ["<recommendation 1>", "<recommendation 2>"],
  "config_adjustments": {
    "<parameter>": <new_value>,
    ...
  }
}

## GRADING CRITERIA
- A: Profitable session with good trade quality (win rate > 65%, positive P&L)
- B: Profitable or break-even, decent execution
- C: Small loss but reasonable decisions
- D: Larger loss, questionable decisions
- F: Significant loss, poor execution or missed opportunities"""


# ==============================================================================
# AI STRATEGIST CLASS
# ==============================================================================

class AIStrategist:
    """
    AI Strategist - Layer 2 of the two-layer decision system.
    
    Called sparingly to set strategy, NOT for individual trades:
    1. get_session_config(): Called ONCE at session start
    2. review_session(): Called ONCE at session end
    
    The AI sets the RULES, the Fast Engine executes them.
    """
    
    def __init__(
        self,
        ai_client,  # AIClient instance
        performance_history_dir: str = "./logs/performance/",
        max_history_sessions: int = 10,
    ):
        """
        Initialize AI Strategist.
        
        Args:
            ai_client: AIClient instance for API calls
            performance_history_dir: Directory to store performance history
            max_history_sessions: Max sessions to keep in memory
        """
        self.ai_client = ai_client
        self.performance_history_dir = performance_history_dir
        self.max_history_sessions = max_history_sessions
        
        # In-memory performance history
        self._session_history: List[SessionPerformance] = []
        
        # Load history from disk if available
        self._load_history()
        
        # Fallback tracking
        self._consecutive_failures = 0
        
        logger.info("AIStrategist initialized")
    
    async def get_session_config(
        self,
        recent_sessions: Optional[List[SessionPerformance]] = None,
        market_context: Optional[MarketContext] = None,
        mode: str = "demo",
    ) -> FastEngineConfig:
        """
        Generate strategy configuration for upcoming session.
        
        This is called ONCE at the start of each session.
        
        Args:
            recent_sessions: Performance data from recent sessions
            market_context: Current market conditions
            mode: "demo" or "live"
        
        Returns:
            FastEngineConfig for the Fast Trading Engine
        """
        sessions = recent_sessions or self._session_history[-5:]
        
        # Build user prompt
        user_prompt = self._build_config_prompt(sessions, market_context, mode)
        
        try:
            # Call AI
            response_text, response_time = await self.ai_client.chat_completion(
                system_prompt=_STRATEGIST_SYSTEM_PROMPT,
                user_prompt=user_prompt,
            )
            
            if response_text is None:
                self._consecutive_failures += 1
                logger.warning(f"AI Strategist call failed, using defaults (failures: {self._consecutive_failures})")
                return self._get_fallback_config(sessions, mode)
            
            # Parse response
            config = self._parse_config_response(response_text)
            if config:
                self._consecutive_failures = 0
                # Apply demo mode adjustments
                config = self._apply_demo_mode_adjustments(config, mode)
                logger.info(
                    f"AI Strategist generated config: "
                    f"aggressiveness={config.aggressiveness:.2f}, "
                    f"max_position={config.max_position_pct:.1%}, "
                    f"min_confidence={config.min_confidence_score:.2f}"
                )
                return config
            else:
                self._consecutive_failures += 1
                logger.warning("Failed to parse AI config response, using defaults")
                return self._get_fallback_config(sessions, mode)
        
        except Exception as e:
            self._consecutive_failures += 1
            logger.error(f"AI Strategist error: {e}")
            return self._get_fallback_config(sessions, mode)
    
    async def review_session(
        self,
        session: SessionInfo,
        performance: SessionPerformance,
        config_used: FastEngineConfig,
    ) -> dict:
        """
        Review session results and get AI insights.
        
        This is called ONCE at the end of each session.
        
        Args:
            session: Session info
            performance: Session performance data
            config_used: Configuration that was used
        
        Returns:
            Review insights dict
        """
        # Store performance
        self._session_history.append(performance)
        if len(self._session_history) > self.max_history_sessions:
            self._session_history.pop(0)
        
        # Save to disk
        self._save_history()
        
        # Build review prompt
        user_prompt = self._build_review_prompt(session, performance, config_used)
        
        try:
            response_text, _ = await self.ai_client.chat_completion(
                system_prompt=_REVIEW_SYSTEM_PROMPT,
                user_prompt=user_prompt,
            )
            
            if response_text:
                insights = self._parse_review_response(response_text)
                if insights:
                    logger.info(f"Session review: Grade {insights.get('session_grade', 'N/A')}")
                    return insights
        
        except Exception as e:
            logger.error(f"AI review error: {e}")
        
        return {"session_grade": "N/A", "error": "Review failed"}
    
    # ========================================================================
    # Prompt Building
    # ========================================================================
    
    def _build_config_prompt(
        self,
        sessions: List[SessionPerformance],
        market_context: Optional[MarketContext],
        mode: str,
    ) -> str:
        """Build user prompt for config generation."""
        lines = []
        
        lines.append(f"## MODE: {mode.upper()}")
        if mode == "demo":
            lines.append("Note: In DEMO mode, be more aggressive to test the system.")
        lines.append("")
        
        # Recent performance
        if sessions:
            lines.append("## RECENT SESSION PERFORMANCE (last 5)")
            total_pnl = sum(s.net_pnl for s in sessions)
            total_trades = sum(s.trades_count for s in sessions)
            total_wins = sum(s.winning_trades for s in sessions)
            win_rate = (total_wins / total_trades * 100) if total_trades > 0 else 0
            
            lines.append(f"- Total P&L (5 sessions): ${total_pnl:+.2f}")
            lines.append(f"- Total Trades: {total_trades}")
            lines.append(f"- Overall Win Rate: {win_rate:.1f}%")
            lines.append("")
            
            for i, s in enumerate(sessions[-5:], 1):
                lines.append(f"Session {i}:")
                lines.append(f"  - P&L: ${s.net_pnl:+.2f}")
                lines.append(f"  - Trades: {s.trades_count} (W:{s.winning_trades} L:{s.losing_trades})")
                lines.append(f"  - Win Rate: {s.win_rate:.1f}%")
                lines.append(f"  - Market: {s.market_direction}")
                lines.append(f"  - Config aggressiveness: {s.config_used.get('aggressiveness', 'N/A')}")
            lines.append("")
        else:
            lines.append("## RECENT SESSION PERFORMANCE")
            lines.append("No recent session data available. First session of the day.")
            lines.append("")
        
        # Market context
        if market_context:
            lines.append(market_context.to_prompt_text())
        else:
            lines.append("## CURRENT MARKET CONTEXT")
            lines.append("Market context data not available.")
        lines.append("")
        
        lines.append("Generate optimal strategy parameters for this session.")
        
        return "\n".join(lines)
    
    def _build_review_prompt(
        self,
        session: SessionInfo,
        performance: SessionPerformance,
        config_used: FastEngineConfig,
    ) -> str:
        """Build user prompt for session review."""
        lines = []
        
        lines.append("## SESSION RESULTS")
        lines.append(f"- Strike Price: ${session.strike_price:,.2f}")
        lines.append(f"- Market Resolution: {performance.market_direction}")
        lines.append(f"- Net P&L: ${performance.net_pnl:+.2f}")
        lines.append(f"- Trades: {performance.trades_count}")
        lines.append(f"- Winning Trades: {performance.winning_trades}")
        lines.append(f"- Losing Trades: {performance.losing_trades}")
        lines.append(f"- Win Rate: {performance.win_rate:.1f}%")
        lines.append(f"- Max Drawdown: ${performance.max_drawdown:.2f}")
        lines.append("")
        
        lines.append("## CONFIG USED")
        config_dict = config_used.to_dict()
        for key, value in config_dict.items():
            if key not in ("generated_at", "generated_by"):
                lines.append(f"- {key}: {value}")
        lines.append("")
        
        lines.append("Review this session and provide insights.")
        
        return "\n".join(lines)
    
    # ========================================================================
    # Response Parsing
    # ========================================================================
    
    def _parse_config_response(self, response_text: str) -> Optional[FastEngineConfig]:
        """Parse AI response into FastEngineConfig."""
        try:
            # Try direct JSON parse
            try:
                data = json.loads(response_text)
            except json.JSONDecodeError:
                # Try to extract JSON from markdown
                match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', response_text, re.DOTALL)
                if match:
                    data = json.loads(match.group(1))
                else:
                    match = re.search(r'\{[^{}]*\}', response_text, re.DOTALL)
                    if match:
                        data = json.loads(match.group(0))
                    else:
                        return None
            
            # Validate and create config
            config = FastEngineConfig(
                aggressiveness=self._clamp(data.get("aggressiveness", 0.5), 0.1, 1.0),
                momentum_threshold=self._clamp(data.get("momentum_threshold", 0.05), 0.01, 0.20),
                entry_delay_seconds=int(self._clamp(data.get("entry_delay_seconds", 30), 10, 60)),
                max_position_pct=self._clamp(data.get("max_position_pct", 0.25), 0.05, 0.50),
                take_profit_pct=self._clamp(data.get("take_profit_pct", 0.12), 0.03, 0.30),
                stop_loss_pct=self._clamp(data.get("stop_loss_pct", 0.08), 0.03, 0.20),
                max_trades_per_session=int(self._clamp(data.get("max_trades_per_session", 3), 1, 5)),
                momentum_direction_weight=self._clamp(data.get("momentum_direction_weight", 0.6), 0.2, 0.8),
                price_vs_strike_weight=self._clamp(data.get("price_vs_strike_weight", 0.4), 0.2, 0.8),
                min_confidence_score=self._clamp(data.get("min_confidence_score", 0.65), 0.5, 0.9),
                min_spread=self._clamp(data.get("min_spread", 0.015), 0.005, 0.05),
                max_spread=self._clamp(data.get("max_spread", 0.12), 0.08, 0.20),
                cooldown_after_loss_seconds=int(self._clamp(data.get("cooldown_after_loss_seconds", 30), 10, 60)),
                generated_at=datetime.now(timezone.utc),
                generated_by="ai_strategist",
            )
            
            # Log reasoning if provided
            reasoning = data.get("reasoning", "")
            if reasoning:
                logger.info(f"AI Strategist reasoning: {reasoning}")
            
            return config
        
        except Exception as e:
            logger.error(f"Failed to parse config response: {e}")
            return None
    
    def _parse_review_response(self, response_text: str) -> Optional[dict]:
        """Parse AI review response."""
        try:
            try:
                return json.loads(response_text)
            except json.JSONDecodeError:
                match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', response_text, re.DOTALL)
                if match:
                    return json.loads(match.group(1))
                match = re.search(r'\{[^{}]*\}', response_text, re.DOTALL)
                if match:
                    return json.loads(match.group(0))
        except Exception as e:
            logger.error(f"Failed to parse review response: {e}")
        return None
    
    def _clamp(self, value, min_val, max_val):
        """Clamp value to range."""
        return max(min_val, min(max_val, value))
    
    # ========================================================================
    # Fallback Configuration
    # ========================================================================
    
    def _get_fallback_config(
        self,
        sessions: List[SessionPerformance],
        mode: str,
    ) -> FastEngineConfig:
        """
        Generate fallback config when AI is unavailable.
        
        Uses rule-based logic based on recent performance.
        """
        # Start with defaults
        config = get_default_config()
        
        # Adjust based on recent performance
        if sessions:
            total_pnl = sum(s.net_pnl for s in sessions[-5:])
            total_trades = sum(s.trades_count for s in sessions[-5:])
            total_wins = sum(s.winning_trades for s in sessions[-5:])
            win_rate = (total_wins / total_trades) if total_trades > 0 else 0.5
            
            if win_rate > 0.65:
                # Winning streak - be more aggressive
                config.aggressiveness = 0.7
                config.max_position_pct = 0.25
                config.min_confidence_score = 0.60
            elif win_rate < 0.35:
                # Losing streak - be conservative
                config.aggressiveness = 0.3
                config.max_position_pct = 0.10
                config.min_confidence_score = 0.75
                config.cooldown_after_loss_seconds = 45
            
            if total_pnl < -50:
                # Significant losses - very conservative
                config.aggressiveness = 0.2
                config.max_position_pct = 0.08
                config.entry_delay_seconds = 45
        
        # Demo mode adjustments
        if mode == "demo":
            config.aggressiveness = min(config.aggressiveness * 1.3, 0.9)
            config.max_position_pct = min(config.max_position_pct * 1.5, 0.35)
            config.min_confidence_score = max(config.min_confidence_score - 0.05, 0.55)
        
        config.generated_by = "fallback"
        return config
    
    def _apply_demo_mode_adjustments(
        self,
        config: FastEngineConfig,
        mode: str,
    ) -> FastEngineConfig:
        """
        Apply demo mode adjustments to config.
        
        In demo mode, we prioritize TESTING over profitability:
        - Lower confidence thresholds (more trades)
        - Higher position sizes (test larger orders)
        - More aggressive parameters
        - Favor price position over momentum (works in flat markets)
        
        This helps test the trading pipeline in low-volatility conditions.
        """
        if mode != "demo":
            return config
        
        # Lower confidence threshold to generate more trades
        # Live: 0.65-0.75 typical
        # Demo: 0.20-0.30 to trade more often even in flat markets
        config.min_confidence_score = max(config.min_confidence_score * 0.4, 0.20)
        
        # Increase aggressiveness for more active trading
        config.aggressiveness = min(config.aggressiveness * 1.2, 0.90)
        
        # Increase position size for better testing
        config.max_position_pct = min(config.max_position_pct * 1.3, 0.35)
        
        # Lower entry delay to trade sooner
        config.entry_delay_seconds = max(int(config.entry_delay_seconds * 0.7), 10)
        
        # Lower momentum threshold to be more sensitive
        config.momentum_threshold = max(config.momentum_threshold * 0.5, 0.01)
        
        # In demo mode, favor price position over momentum for flat markets
        # This allows trading even when momentum is zero
        config.momentum_direction_weight = 0.3  # Less weight on momentum
        config.price_vs_strike_weight = 0.7     # More weight on price position
        
        # Enable hybrid strategy mode for demo
        config.strategy_mode = "hybrid"
        config.low_volatility_threshold = 0.1
        config.price_position_min_distance_pct = 0.05  # 0.05% min distance for price trades
        
        logger.info(
            f"Demo mode adjustments applied: "
            f"min_confidence={config.min_confidence_score:.2f}, "
            f"entry_delay={config.entry_delay_seconds}s, "
            f"weights=({config.momentum_direction_weight:.1f}/{config.price_vs_strike_weight:.1f})"
        )
        
        return config
    
    # ========================================================================
    # Persistence
    # ========================================================================
    
    def _load_history(self) -> None:
        """Load performance history from disk."""
        history_file = os.path.join(self.performance_history_dir, "session_history.jsonl")
        
        if not os.path.exists(history_file):
            return
        
        try:
            with open(history_file, "r") as f:
                for line in f:
                    if line.strip():
                        data = json.loads(line)
                        perf = SessionPerformance(
                            session_id=data.get("session_id", ""),
                            session_time=datetime.fromisoformat(data.get("session_time", datetime.now(timezone.utc).isoformat())),
                            strike_price=data.get("strike_price", 0.0),
                            starting_balance=data.get("starting_balance", 100.0),
                            ending_balance=data.get("ending_balance", 100.0),
                            net_pnl=data.get("net_pnl", 0.0),
                            trades_count=data.get("trades_count", 0),
                            winning_trades=data.get("winning_trades", 0),
                            losing_trades=data.get("losing_trades", 0),
                            win_rate=data.get("win_rate", 0.0),
                            avg_trade_pnl=data.get("avg_trade_pnl", 0.0),
                            max_drawdown=data.get("max_drawdown", 0.0),
                            market_direction=data.get("market_direction", "UNKNOWN"),
                            btc_volatility=data.get("btc_volatility", 0.0),
                            config_used=data.get("config_used", {}),
                        )
                        self._session_history.append(perf)
            
            # Keep only recent sessions
            if len(self._session_history) > self.max_history_sessions:
                self._session_history = self._session_history[-self.max_history_sessions:]
            
            logger.info(f"Loaded {len(self._session_history)} sessions from history")
        
        except Exception as e:
            logger.error(f"Failed to load history: {e}")
    
    def _save_history(self) -> None:
        """Save performance history to disk."""
        os.makedirs(self.performance_history_dir, exist_ok=True)
        history_file = os.path.join(self.performance_history_dir, "session_history.jsonl")
        
        try:
            with open(history_file, "w") as f:
                for perf in self._session_history:
                    f.write(json.dumps(perf.to_dict()) + "\n")
        except Exception as e:
            logger.error(f"Failed to save history: {e}")
    
    def get_recent_performance(self, count: int = 5) -> List[SessionPerformance]:
        """Get recent session performance."""
        return self._session_history[-count:]
    
    def get_overall_stats(self) -> dict:
        """Get overall trading statistics."""
        if not self._session_history:
            return {"total_sessions": 0}
        
        total_pnl = sum(s.net_pnl for s in self._session_history)
        total_trades = sum(s.trades_count for s in self._session_history)
        total_wins = sum(s.winning_trades for s in self._session_history)
        
        return {
            "total_sessions": len(self._session_history),
            "total_pnl": total_pnl,
            "total_trades": total_trades,
            "win_rate": (total_wins / total_trades * 100) if total_trades > 0 else 0,
            "avg_pnl_per_session": total_pnl / len(self._session_history),
        }


# ==============================================================================
# Helper function to create MarketContext from snapshot
# ==============================================================================

def create_market_context(
    current_price: float,
    price_1h_ago: Optional[float],
    volatility_1h: float,
    up_book_depth: float,
    down_book_depth: float,
    up_spread: float,
    down_spread: float,
) -> MarketContext:
    """
    Create MarketContext from market data.
    
    Args:
        current_price: Current BTC price
        price_1h_ago: BTC price 1 hour ago (for trend calculation)
        volatility_1h: Average $/s price movement over last hour
        up_book_depth: Total shares at top 3 levels of UP book
        down_book_depth: Total shares at top 3 levels of DOWN book
        up_spread: UP token bid-ask spread
        down_spread: DOWN token bid-ask spread
    
    Returns:
        MarketContext object
    """
    # Calculate 1h trend
    if price_1h_ago and price_1h_ago > 0:
        trend = ((current_price - price_1h_ago) / price_1h_ago) * 100
    else:
        trend = 0.0
    
    # Determine if high volatility period
    current_hour = datetime.now(timezone.utc).hour
    # High volatility: US market hours (14:30-21:00 UTC) and overlaps
    is_high_vol = current_hour in [14, 15, 16, 17, 18, 19, 20, 21]
    
    return MarketContext(
        current_btc_price=current_price,
        btc_price_1h_ago=price_1h_ago,
        btc_1h_trend=trend,
        btc_volatility_1h=volatility_1h,
        current_hour_utc=current_hour,
        is_high_volatility_period=is_high_vol,
        order_book_depth_up=up_book_depth,
        order_book_depth_down=down_book_depth,
        avg_spread_up=up_spread,
        avg_spread_down=down_spread,
    )
