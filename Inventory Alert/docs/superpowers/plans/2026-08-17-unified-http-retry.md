# Unified HTTP Retry Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Centralize synchronous HTTP retry behavior while preserving every client's contracts.

**Architecture:** `app/http_retry.py` owns retry classification, bounded backoff, safe logging, and exhaustion metadata. Clients retain response parsing and public exceptions.

**Tech Stack:** Python 3.11+, httpx, logging, pytest

## Tasks

- [ ] Build and test the common retry executor.
- [ ] Migrate Saihe, AIDA, and Jijia clients with compatibility tests.
- [ ] Migrate Feishu clients while preserving non-idempotent safety.
- [ ] Run the full suite, diff checks, and logging verification.
