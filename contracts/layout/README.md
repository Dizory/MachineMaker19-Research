# MM-09 · Предварительная проверка привязок

Рабочий пример для [параллельной проверки MCP и CLI](https://github.com/Dizory/MachineMaker19-Research/pull/1#issuecomment-7690248699). Два вхождения с одинаковым именем и файлом `images/slide.osd` относятся к разным узлам станка. Одно из них находится во вложенной сборке. Пример проверяет назначение по ID вхождения.

Вызовите `preview_machine_layout` с полным локальным путём `path` к [example.mm.json](example.mm.json) и объектом `layout` из [layout.json](layout.json). Сравните результат как JSON с [expected.json](expected.json). Порядок полей объекта не важен, порядок элементов массивов важен. Для независимой реализации достаточно тех же двух входов. Бинарные файлы не нужны.

## Сверка через stdio

Из корня Research с соседней рабочей копией MachineMakerMcp `8e8d395` или совместимой сборкой выполните команды в PowerShell. Нужны Python 3.11+ и .NET SDK 10.

```powershell
dotnet build ../MachineMakerMcp/MachineMakerMcp.slnx -c Release
$server = "../MachineMakerMcp/src/MachineMakerMcp/bin/Release/net10.0/MachineMakerMcp.dll"
python -B tools/verify_layout.py $server
```

[Скрипт](../../tools/verify_layout.py) сверяет полный ответ, шесть кодов ошибок и повторный запрос в одном сеансе. Сервер может выводить ожидаемые ошибки в stderr. Успешная сверка заканчивается строкой `MM-09 passed` и кодом выхода 0.

Для независимых примеров добавьте `--case` с путями к манифесту, плану и ожидаемому JSON. Для отрицательного примера укажите `--reject` с манифестом, планом и кодом ошибки. Оба параметра можно повторять. Например, для файлов в каталоге `cases` команда выглядит так

```powershell
python -B tools/verify_layout.py $server --case cases/demo.mm.json cases/ok.json cases/expected.json --reject cases/demo.mm.json cases/missing.json LAYOUT_INCOMPLETE
```

Для локальной проверки использовали также синтетическое дерево с моделью в корне и вторым вхождением того же файла на дочернем узле. У обоих цель Base. Прошла проверка полного ответа и отказа при пустых привязках. Подмена `false` числом 0 в эталоне и неверный ожидаемый код ошибки по отдельности вызвали отказ скрипта.

## Сопоставление с геометрией OSD

При наличии сборки с `inspect_machine_layout` и локальной установки MachineMaker добавьте `--installation`. Из корня Research с тем же `$server` выполните

```powershell
foreach ($version in 19, 20) {
    $mm = "$env:ProgramData/Sprut Technology/SprutCAM/Version $version/MachineMaker"
    python -B tools/verify_layout.py $server --installation $mm
    if ($LASTEXITCODE) { throw "MM-09 failed for $version" }
}
```

Для каждой установки скрипт создаёт временные копии учебного `LowerEDMHead.osd` под двумя именами и заполняет SHA-256 в копии манифеста. На каждом шаге он сопоставляет ответ `inspect_machine_layout` со списком привязок `preview_machine_layout` и результатами `inspect_assembly`. Матрица OSD остаётся свойством модели. Она сама по себе не задаёт положение каждого экземпляра в станке.

| Состояние | geometryChecked | millimetresDeclared | assemblyComplete |
|---|---|---|---|
| Исходные копии | true | true | true |
| Единицы неизвестны | true | false | true |
| В diagnostics есть converter_error | true | true | false |
| Манифест сообщает об ошибке CH | true | true | false |
| Изменён байт общего файла | false | true | false |
| Общий файл восстановлен | true | true | true |

Во всех шести состояниях на обеих установках получили ожидаемые ответы. Изменённый файл дал `OSD_DIGEST_MISMATCH` у X и Y, у Z сохранился статус `ok`. В каждом ответе две модели и три назначения. Флаги `chChecked` и `kinematicsChecked` равны `false`.

## Правила первой проверки

- Формат манифеста остаётся [mm.assembly/1](../README.md). В `layout.nodes` один корень Base с `parent=null` и по одному узлу X, Y, Z. Родитель каждого узла оси должен существовать, путь к Base не должен содержать циклов. Положение родителя в массиве произвольное.
- В `layout.bindings` ровно одно назначение для каждого узла манифеста с непустой ссылкой `model`. Пустой ID корня сборки допустим, если у него тоже есть модель. Узлы без модели не назначаются. Вхождения могут иметь общую цель. Идентификаторы сравниваются с учётом регистра.
- В ответе `nodes` сохраняет порядок узлов станка. Массив `assignments` упорядочен по вхождениям в манифесте. Сервер возвращает исходные `units` и `diagnostics`. В этом примере отсутствие OSD намеренно. Поле `geometryChecked=false` означает, что проверена только структура назначений. Геометрия, станочные координаты и движение требуют отдельных проверок.

## Штатный шаблон для примера

Для дерева из [layout.json](layout.json) в MachineCore 19 и 20 подходит `MillMachine_3d_Z_Tool_YX_Workpiece`. На каждой установке создали отдельный `MillingMachine`, вызвали `EnableGeneric()` и проверили успешный результат `ChangeKinematicsByTemplateType`. Родителей прочитали через `GetIncomingConnectionPlace(true).Connection.Parent.Owner`. Детали сопоставили по ссылке `Node` из результата `GenericGeometryTemplate.Generate`, как в [проверке шаблонов](../../tools/Probe-GenericLayouts.ps1).

| Цель в плане | Имя в MachineCore | Родитель в MachineCore | Штатные детали |
|---|---|---|---|
| Base | TextBase | нет | base, column |
| Y | Axis Y | TextBase | saddle_y |
| X | Axis X | Axis Y | table |
| Z | Axis Z | TextBase | spindle, head |
| вне плана | Enclosure | TextBase | нет |

В обеих версиях получили пять узлов и шесть деталей. У корня и Enclosure нет адреса оси. Чтобы найти Base, проверяем отсутствие родителя. Оси сопоставляем по `AxisParameters.Address`. Служебный Enclosure оставляем в штатном дереве. Назначать ему деталь через текущий план нельзя.

У извлечённого текстового ресурса шаблона в обеих версиях одинаковый SHA-256 `946c9a2ee57312ee226b64e0552321fdcd25d3590bcee10485456d71c7d92f7e`. Проверка охватывает связи узлов до сохранения. Положение импортированных вхождений, единицы и повторное чтение схемы с собственными OSD требуют отдельной сверки. Для другого дерева успешного `preview_machine_layout` недостаточно, чтобы выбрать этот шаблон.

## Контрольные ошибки

Для каждой строки начните с исходного `layout.json`. Меняйте только указанное поле или запись. Индексы отсчитываются от нуля.

| Изменение | Ожидаемый код |
|---|---|
| У Y задать родителя X, замкнув цикл | `LAYOUT_TREE` |
| У первой привязки задать `nodeId="/Items/0"` | `LAYOUT_SOURCE` |
| У первой привязки задать `target="z"` | `LAYOUT_TARGET` |
| Добавить вторую привязку `/Items/1` к X | `LAYOUT_DUPLICATE` |
| Удалить первую привязку | `LAYOUT_INCOMPLETE` |
| В объект layout добавить лишнее поле `typo=true` | `LAYOUT_FORMAT` |

После шести ошибок повторите исходный запрос в том же сеансе. Ожидается прежний полный ответ. При сверке укажите коммит, изменённый вход и точное расхождение. Реальные сборки для публикации не нужны.
