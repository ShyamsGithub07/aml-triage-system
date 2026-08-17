"""
Phase 4 — Layer 3: LLM Alert Narrative Engine
===============================================
Uses a locally running Llama 3 model (via Ollama) to generate
plain-English analyst narratives for each alert.

Why LLM narratives?
    A risk score of 0.87 tells an analyst nothing useful.
    A narrative like:
        "Account A7F3 made 4 transfers of $2,400 within 6 hours
         to 3 different counterparties, all below the $3,000 CTR
         threshold, totalling $9,600. The account also appears in
         a 7-node transaction cluster with 2 previously flagged
         accounts. This pattern is consistent with structuring."
    ...tells an analyst exactly what to investigate.

    This is explainable AI in a compliance context — the LLM
    doesn't make the decision, it EXPLAINS the machine's decision
    in language an investigator can act on.

Why Ollama + Llama 3 (not OpenAI GPT)?
    - Runs entirely offline — no data leaves your machine
    - GDPR compliant by design (no data sent to third parties)
    - Free — no API costs
    - Realistic for financial services where data residency matters

Functions:
    LLMNarrator.__init__()         — connects to Ollama
    LLMNarrator.build_prompt()     — constructs the analyst prompt
    LLMNarrator.generate()         — calls Llama 3 for one alert
    LLMNarrator.batch_generate()   — generates narratives for many alerts
    LLMNarrator.fallback_narrative() — rule-based fallback if LLM fails
"""

import ollama
import pandas as pd
from pathlib import Path
from typing import Optional
import time

# ── Ollama config (from .env ideally, hardcoded here for simplicity) ──
OLLAMA_MODEL = "llama3"
OLLAMA_HOST  = "http://localhost:11434"

# ── Rule code → human-readable description mapping ────────────────────
RULE_DESCRIPTIONS = {
    "R01_STRUCTURING":   "structuring (multiple sub-$3,000 transfers in 24 hours)",
    "R02_LARGE_CASH":    "large cash transaction above the $10,000 CTR threshold",
    "R03_RAPID_INOUT":   "rapid in-out movement (funds received and sent out within 2 hours)",
    "R04_ROUND_NUMBERS": "suspiciously round transaction amount",
    "R05_CROSS_CURRENCY":"cross-currency transaction (payment and receiving currencies differ)",
    "R06_HIGH_VELOCITY": "high transaction velocity (10+ transfers in one hour)",
    "R07_HIGH_RISK_CCY": "use of high-risk or privacy currency (Bitcoin/Monero/Zcash)",
}


class LLMNarrator:
    """
    Generates plain-English AML analyst narratives using Llama 3.

    Usage:
        narrator = LLMNarrator()
        narrative = narrator.generate(alert_row)
    """

    def __init__(self):
        """
        Initialises the Ollama client and verifies the model is available.
        """
        self.client = ollama.Client(host=OLLAMA_HOST)
        self._verify_model()


    def _verify_model(self) -> None:
        """
        Checks that Llama 3 is pulled and available in Ollama.
        Raises RuntimeError with instructions if not found.
        """
        try:
            models = self.client.list()
            model_names = [m.model for m in models.models]
            if not any(OLLAMA_MODEL in name for name in model_names):
                raise RuntimeError(
                    f"[LLMNarrator] Model '{OLLAMA_MODEL}' not found.\n"
                    f"Run: ollama pull {OLLAMA_MODEL}"
                )
            print(f"[LLMNarrator] Model '{OLLAMA_MODEL}' ready")
        except Exception as e:
            print(f"[LLMNarrator] WARNING: Could not verify model: {e}")
            print("[LLMNarrator] Will use fallback narratives if LLM unavailable")


    def build_prompt(self, alert: dict) -> str:
        """
        Constructs the analyst prompt for a single alert.

        Prompt engineering principles used here:
            1. Role assignment — "You are an AML analyst"
               This primes the model to use domain language.

            2. Structured context — provide all relevant facts
               as bullet points so the model doesn't hallucinate.

            3. Output constraints — specify exactly what we want:
               3 sentences, SAR-ready, no speculation.

            4. Example format — the model follows patterns better
               when we describe the expected output structure.

        Args:
            alert: dict with keys:
                from_account, to_account, amount_paid,
                payment_format, payment_currency,
                rule_flags, anomaly_score, graph_score,
                combined_score, community_id, in_cycle

        Returns:
            Formatted prompt string for Llama 3.
        """
        # Convert rule codes to human-readable descriptions
        rule_text = ""
        for flag in alert.get("rule_flags", []):
            desc = RULE_DESCRIPTIONS.get(flag, flag)
            rule_text += f"\n  - {desc}"

        cycle_text = (
            "The sending account is part of a circular transaction chain."
            if alert.get("in_cycle", 0) == 1
            else ""
        )

        cluster_text = (
            f"The account belongs to transaction cluster #{alert.get('community_id', 'unknown')}, "
            f"which contains multiple flagged accounts."
            if alert.get("community_id", -1) != -1
            else ""
        )

        prompt = f"""You are a senior AML analyst writing a Suspicious Activity Report (SAR) narrative.

Transaction details:
  - Sending account:    {alert.get('from_account', 'UNKNOWN')}
  - Receiving account:  {alert.get('to_account', 'UNKNOWN')}
  - Amount paid:        ${alert.get('amount_paid', 0):,.2f}
  - Payment format:     {alert.get('payment_format', 'UNKNOWN')}
  - Currency:           {alert.get('payment_currency', 'UNKNOWN')}

Detection results:
  - Rules triggered:{rule_text}
  - Anomaly score:      {alert.get('anomaly_score', 0):.3f} (scale 0-1, higher = more suspicious)
  - Graph risk score:   {alert.get('graph_score', 0):.3f} (scale 0-1, higher = more suspicious)
  - Combined risk:      {alert.get('combined_score', 0):.3f}
  {cycle_text}
  {cluster_text}

Write a concise 3-sentence SAR narrative explaining:
1. What suspicious activity was detected and why it is concerning
2. What the transaction pattern suggests about the typology
3. What an investigator should examine next

Rules:
- Use professional AML language
- Do not speculate beyond the data provided
- Do not mention account tokens as if they are real names
- Keep it under 100 words"""

        return prompt


    def fallback_narrative(self, alert: dict) -> str:
        """
        Rule-based fallback narrative used when Ollama is unavailable.
        Generates a template-based description from the alert data.

        This ensures the system degrades gracefully — alerts still
        get narratives even if the LLM is down.
        """
        rules = alert.get("rule_flags", [])
        rule_text = ", ".join(
            RULE_DESCRIPTIONS.get(r, r) for r in rules
        ) if rules else "anomalous transaction pattern"

        narrative = (
            f"Transaction flagged for: {rule_text}. "
            f"Risk scores — anomaly: {alert.get('anomaly_score', 0):.3f}, "
            f"graph: {alert.get('graph_score', 0):.3f}, "
            f"combined: {alert.get('combined_score', 0):.3f}. "
            f"Recommend investigator review of account activity "
            f"within the relevant time window."
        )
        return narrative


    def generate(self, alert: dict, timeout_seconds: int = 30) -> str:
        """
        Generates a single narrative for one alert using Llama 3.

        Args:
            alert:           dict of alert fields (see build_prompt)
            timeout_seconds: max time to wait for LLM response

        Returns:
            Narrative string (from LLM or fallback).
        """
        prompt = self.build_prompt(alert)

        try:
            response = self.client.chat(
                model=OLLAMA_MODEL,
                messages=[{"role": "user", "content": prompt}],
                options={
                    "temperature": 0.3,   # low temperature = consistent, factual output
                    "num_predict": 150,   # max tokens — keeps narratives concise
                }
            )
            return response.message.content.strip()

        except Exception as e:
            print(f"[LLMNarrator] LLM failed: {e} — using fallback")
            return self.fallback_narrative(alert)


    def batch_generate(
        self,
        alerts_df: pd.DataFrame,
        max_alerts: int = 500
    ) -> pd.DataFrame:
        """
        Generates narratives for a batch of alerts.

        Why limit to 500?
            Each LLM call takes ~2-5 seconds on local hardware.
            500 alerts = ~20-40 minutes. For a portfolio project
            we generate for the top 500 by combined_score.
            In production this would run as a background job.

        Args:
            alerts_df:  DataFrame of alerts (output of orchestrator)
            max_alerts: maximum number of narratives to generate

        Returns:
            alerts_df with a new 'llm_narrative' column.
        """
        print(f"\n[LLMNarrator] Generating narratives for top "
              f"{min(max_alerts, len(alerts_df))} alerts ...")

        # Sort by combined_score — generate for highest risk first
        df = alerts_df.copy().sort_values(
            "combined_score", ascending=False
        ).head(max_alerts)

        narratives = []
        for i, (_, row) in enumerate(df.iterrows()):
            alert = row.to_dict()
            narrative = self.generate(alert)
            narratives.append(narrative)

            if (i + 1) % 50 == 0:
                print(f"  Generated {i+1}/{min(max_alerts, len(df))} narratives")

        df["llm_narrative"] = narratives

        # For alerts beyond max_alerts, use fallback
        remaining = alerts_df[~alerts_df.index.isin(df.index)].copy()
        if len(remaining) > 0:
            remaining["llm_narrative"] = remaining.apply(
                lambda row: self.fallback_narrative(row.to_dict()), axis=1
            )
            df = pd.concat([df, remaining], ignore_index=True)

        print(f"[LLMNarrator] Narratives complete — "
              f"{len(df[df['llm_narrative'].notna()]):,} generated")
        return df
