# 0004. LangGraph for workflows, behind an Orchestrator interface

- **Status:** Accepted
- **Date:** 2026-12-16

## Context
Workflows need durable state, checkpoints, pauses for people, fan-out and replay.

## Decision
Use the open-source LangGraph library with its Postgres checkpointer, self-hosted. Workflows call an `Orchestrator` interface and the `Worker` interface, never a specific agent SDK. LangGraph is the single source of workflow state, even when a runtime such as kagent also keeps sessions.

## Consequences
Mature checkpointing and human-in-the-loop support. Ties workflow code to LangGraph concepts, contained behind the interface.

## Revisit when
A workflow engine such as Temporal clearly beats it on durability or operations in a bake-off, or LangGraph's license or direction changes.
