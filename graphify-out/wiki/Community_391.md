# Community 391

> 19 nodes · cohesion 0.13

## Key Concepts

- **syscalls.py** (16 connections) — `aios/core/syscalls.py`
- **SyscallDispatcher** (7 connections) — `aios/core/syscalls.py`
- **SyscallType** (7 connections) — `aios/core/syscalls.py`
- **.dispatch()** (6 connections) — `aios/core/syscalls.py`
- **SyscallRequest** (5 connections) — `aios/core/syscalls.py`
- **SyscallResponse** (5 connections) — `aios/core/syscalls.py`
- **SyscallError** (3 connections) — `aios/core/syscalls.py`
- **.register()** (3 connections) — `aios/core/syscalls.py`
- **.add_error()** (2 connections) — `aios/core/hooks.py`
- **Enum** (2 connections)
- **.__init__()** (1 connections) — `aios/core/syscalls.py`
- **Exception** (1 connections)
- **SyscallHandler** (1 connections)
- **Syscall layer — typed dispatch for agent→kernel interactions. Every agent call…** (1 connections) — `aios/core/syscalls.py`
- **Request envelope — what an agent sends to the kernel.** (1 connections) — `aios/core/syscalls.py`
- **Response envelope — what kernel returns to agent.** (1 connections) — `aios/core/syscalls.py`
- **Raised by syscall handlers on non-recoverable errors.** (1 connections) — `aios/core/syscalls.py`
- **Dispatch typed syscalls to registered handlers.** (1 connections) — `aios/core/syscalls.py`
- **Dispatch a syscall. Fires hooks before and after.** (1 connections) — `aios/core/syscalls.py`

## Relationships

- [Community 77](Community_77.md) (4 shared connections)
- [Community 355](Community_355.md) (4 shared connections)
- [Community 354](Community_354.md) (4 shared connections)
- [Community 4](Community_4.md) (3 shared connections)
- [Community 279](Community_279.md) (2 shared connections)
- [Community 308](Community_308.md) (1 shared connections)
- [Community 226](Community_226.md) (1 shared connections)
- [Community 382](Community_382.md) (1 shared connections)
- [Rubric Evaluation](Rubric_Evaluation.md) (1 shared connections)

## Source Files

- `aios/core/hooks.py`
- `aios/core/syscalls.py`

## Audit Trail

- EXTRACTED: 39 (91%)
- INFERRED: 4 (9%)
- AMBIGUOUS: 0 (0%)

---

*Part of the graphify knowledge wiki. See [index](index.md) to navigate.*