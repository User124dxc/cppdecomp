Сюда можно положить архивы для офлайн-установки:
  ghidra_*_PUBLIC_*.zip   (https://github.com/NationalSecurityAgency/ghidra/releases)
  retdec-*.zip            (https://github.com/avast/retdec/releases)

Установщик выбирает источник Ghidra в таком порядке:
  1) -GhidraDir / -GhidraZip, указанные вручную
  2) installer\vendor  - своя сборка в комплекте (приоритетный вариант)
  3) installer\offline - эта папка
  4) скачивание с GitHub

Подготовить свою сборку: tools\prepare_ghidra.ps1
Собрать дистрибутив:     tools\make_bundle.ps1 -Zip
