# 0003. Python core; TypeScript for Pi and the control center

- **Status:** Accepted
- **Date:** 2026-12-16

## Context
LangGraph, FastAPI, most evals and data tooling are Python. Pi is TypeScript. A modern control center is easiest in TypeScript and React.

## Decision
Python (managed with uv) for the API, orchestration, harness, classifiers and the CLI. TypeScript for Pi extensions and the control center. Scripts are Python, never bash-only or PowerShell-only, so they run on macOS, Linux and Windows.

## Consequences
Two languages and two toolchains. Contracts as JSON Schema keep both sides honest.

## Revisit when
The TypeScript side grows into business logic that duplicates the Python core.
