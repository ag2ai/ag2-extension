# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Grades.com reviews extension for AG2.

Grades.com (https://www.grades.com) collects a business's customer reviews from
Google and other review sites in one place. This extension wraps the Grades.com
Reviews API as agent tools: list the businesses an API key can reach, search
reviews, summarize ratings for a period, draft a reply (text only, nothing is
posted) and send a review request email, which asks a person first by default.

Maintained by the Grades.com team (@mikemelen).
"""

from .toolkit import ALL_TOOL_NAMES, READ_ONLY_TOOL_NAMES, GradesToolkit

__all__ = ("ALL_TOOL_NAMES", "READ_ONLY_TOOL_NAMES", "GradesToolkit")
