# Contribuire

- **Bug**: apri una issue con i passaggi per riprodurlo.
- **Modifica al gate** (`.claude/hooks/gate.py`): aggiungi in `tests/template/test_gate.py` un test che fallisce senza la modifica. Solo libreria standard, Python 3.9 o successivo.
- **Modifica a un agente o a una skill**: descrivi nella pull request la sessione in cui il comportamento era sbagliato e che cosa cambia.
- **File di Spec Kit** (`.specify/`, `speckit-*`): non modificarli a mano, si aggiornano dalla fonte. Fa eccezione la costituzione.

```bash
python3 -m unittest discover -s tests/template
```

I commit seguono [Conventional Commits](https://www.conventionalcommits.org/it/).
