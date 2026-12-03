
# -*- coding: utf-8 -*-
"""
autograder_student.py : prova local del segon lliurament.

Executa el MATEIX codi que fa servir Gradescope (runner.py per executar les
vostres classes i scoring.py per puntuar), però amb respostes de mostra:
- Fase 1: les mateixes 95 cerques de prompt que Gradescope.
- Fase 2: 100 consultes de mostra (Gradescope en fa 1,000 de diferents).
- Fase 3: 2 transicions de mostra (Gradescope en fa 3 de diferents).

Els temps de les Fases 2 i 3 s'escalen per estimar el temps de Gradescope.
"""


import json
import sys
from pathlib import Path

import runner
import scoring


def find_samples_dir():
    """Busca la carpeta sample_answers."""
    current = Path(__file__).resolve().parent

    for folder in [current, *current.parents]:
        candidate = folder / "sample_answers"

        if candidate.is_dir():
            return candidate

    raise FileNotFoundError(
        "No se encuentra la carpeta sample_answers."
    )


def main():
    samples_dir = find_samples_dir()

    phase1_file = samples_dir / "phase1_counts.json"
    phase2_file = samples_dir / "phase2_sample.json"
    phase3_file = samples_dir / "phase3_sample.json"

    for file in [phase1_file, phase2_file, phase3_file]:
        if not file.is_file():
            raise FileNotFoundError(f"No se encuentra: {file}")

    config = {
        "submission_dir": str(Path(__file__).resolve().parent / "submission"),
        "source_dir": str(Path(__file__).resolve().parent.parent / "autograder"),
    }

    if len(sys.argv) > 1:
        config["vectors_path"] = sys.argv[1]

    print("=" * 65)
    print("AUTOGRADER LOCAL")
    print("=" * 65)

    with open(phase1_file, encoding="utf-8") as f:
        phase1_answers = json.load(f)

    with open(phase2_file, encoding="utf-8") as f:
        phase2_answers = json.load(f)

    with open(phase3_file, encoding="utf-8") as f:
        phase3_answers = json.load(f)

    test_runner = runner.Runner(
        config,
        progress_path=None,
        capture=False
    )

    print("\nFASE 1")
    phase1_results = test_runner.run_phase1(phase1_answers)
    print(phase1_results)

    print("\nFASE 2")
    phase2_results = test_runner.run_phase2(phase2_answers)
    print(phase2_results)

    print("\nFASE 3")
    phase3_results = test_runner.run_phase3(phase3_answers)
    print(phase3_results)


if __name__ == "__main__":
    main()
