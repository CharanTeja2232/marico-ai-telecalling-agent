"""Language facts shared by the scheduler, the agent and the data-quality report."""

from __future__ import annotations

# Workbook language name -> BCP-47 code used by Sarvam.
CODES = {"Hindi": "hi-IN", "English": "en-IN", "Telugu": "te-IN", "Tamil": "ta-IN", "Gujarati": "gu-IN",
         "Marathi": "mr-IN", "Kannada": "kn-IN", "Malayalam": "ml-IN", "Bengali": "bn-IN", "Odia": "od-IN",
         "Punjabi": "pa-IN", "Assamese": "as-IN"}

# Languages Bulbul v3 can speak (ADR-003, Phase 0 report). Outside this set the agent cannot
# answer in voice at all; inside it, a language still has to be *enabled* (templates written
# and reviewed, config `calling.enabled_languages`) before the AI calls in it.
TTS_LANGUAGES = {"Hindi", "English", "Bengali", "Tamil", "Telugu", "Kannada", "Malayalam", "Marathi",
                 "Gujarati", "Punjabi", "Odia"}
