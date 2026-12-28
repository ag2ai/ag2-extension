# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Outcrawl search and scrape extension for AG2.

Outcrawl (https://outcrawl.ai) is a scrape and search API for AI agents. This
extension wraps its REST API as agent tools: web search, optionally returning
each result page as markdown in the same call, and reading a single URL as
markdown, HTML, or links.

Maintained by @heydryft.
"""

from .toolkit import (
    OutcrawlAPIError,
    OutcrawlScrapeResult,
    OutcrawlSearchResponse,
    OutcrawlSearchResult,
    OutcrawlToolkit,
    ScrapeFormat,
)

__all__ = (
    "OutcrawlAPIError",
    "OutcrawlScrapeResult",
    "OutcrawlSearchResponse",
    "OutcrawlSearchResult",
    "OutcrawlToolkit",
    "ScrapeFormat",
)
