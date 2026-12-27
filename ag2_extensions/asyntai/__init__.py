# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Asyntai website knowledge extension for AG2.

Asyntai (https://asyntai.com) is an AI chatbot for websites. It answers visitors
from the website's own pages, documents and knowledge base, and it captures leads.
This extension wraps its REST API as agent tools, so an agent can ask that
knowledge base, add knowledge to it, and read the collected leads and conversations.

Docs: https://asyntai.com/documentation/integrations/ag2/

Maintained by @asyntai.
"""

from .toolkit import (
    AsyntaiAnswer,
    AsyntaiConversation,
    AsyntaiKnowledgeAdded,
    AsyntaiKnowledgeEntries,
    AsyntaiLeads,
    AsyntaiToolkit,
    AsyntaiWebsites,
)

__all__ = (
    "AsyntaiAnswer",
    "AsyntaiConversation",
    "AsyntaiKnowledgeAdded",
    "AsyntaiKnowledgeEntries",
    "AsyntaiLeads",
    "AsyntaiToolkit",
    "AsyntaiWebsites",
)
