"""cppdecomp — AI-ассистированная декомпиляция C++ проектов.

Пайплайн: бинарник -> декомпилятор (Ghidra/RetDec/objdump/dumpbin) -> псевдокод ->
локальная LLM -> читаемый C++ + отчёт.

Только стандартная библиотека Python.
"""

from .config import VERSION

__version__ = VERSION
__all__ = ["__version__"]
