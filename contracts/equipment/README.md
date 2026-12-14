# MM-10 · Выбор сменного стола

В [MachineMakerMcp f35de02](https://github.com/Dizory/MachineMakerMcp/commit/f35de02b46dd7dc39f86c58a541f90d57059cc62) вызов `inspect_milling_equipment(path, sourceSha256)` читает только два проверенных XML. Снимок ограничен 16 КиБ. Хеш проверяется до чтения структуры, внешние ссылки не открываются. Выходы различаются по полным путям, хотя подписи совпадают.

## Сверка SINO SVB1160 с CNC320R

Файл `Machines/Schemas/Milling/4-axis/SINO SVB1160/SINO SVB1160.xml` в местных установках 19.11.0 и 20.4.1 имеет размер 10 706 байт и SHA-256 `ac60782147f4b4b27e1be7a6bc6e314e48aa7eae9cc99cdc0375f04d0a5dfd71`. Внутри указан MachineMakerVersion 17.0.0.830. [Андрей подтвердил хеш и пути](https://github.com/Dizory/MachineMaker19-Research/pull/1#issuecomment-7710264058). В экземпляре селектора нет переопределения. По его Type находим определение TCaseNode, затем по ActiveNode выбираем BaseMachineEquipment2. В результате получаем два выхода с подписью Workpiece.

| Выход | Путь в развёрнутом XML | Матрица промежуточного узла |
|---|---|---|
| Стол | `Schema/AxisY/AxisX/SimpleWorkpieceWrapper0/Workpiece0` | Сдвиг (−580, −310, −777) мм |
| Планшайба | `Schema/AxisY/AxisX/ConnectorBlock1/CNC320R_2_SelectorBlock/BaseMachineEquipment2/AxisA1/SimpleWorkpieceWrapper/Workpiece` | Поворот Y на −270° |

Матрица ConnectorBlock1 задаёт (−100, 100, 0) мм. TransformData основания задаёт (−40, −410, −567) мм с нулевыми углами. В определении типа основания TComplexTransformation3d ссылается на эти поля. У AxisA1 указан поворот Y на −90° и Scale = −1. Результат MCP содержит эти матрицы по отдельности, в порядке строк для вектора-столбца. Статическое чтение не определяет мировое положение.

## Независимый синтетический пример

[bench.xml](bench.xml) содержит 2763 байта с LF, SHA-256 `23300f5d11225e63076469400ef57dd793ffb574951851fec2a46a30e864e31c`. Ветвь Seat записана до Table. У обеих точек подпись Part. В ответе первым идёт базовое крепление независимо от порядка объявления.

- `Schema/SlideY/SlideX/Table/PartA` имеет сдвиг обёртки (0, 0, 23) мм.
- `Schema/SlideY/SlideX/Seat/Choice/Module/Tilt/Face/PartB` находится под выбранным Module. Матрица Seat задаёт (12, −5, 0) мм. TransformData модуля содержит (4, −6, 9) мм. У Tilt поворот Y на −90°, у Face на −270°.

Из корня Research запустите `python -B -O tools/verify_equipment_mcp.py <путь-к-MachineMakerMcp.dll>`. Дополнительно можно указать оба локальных пути к сверенным SINO SVB1160.xml. При проверке через stdio использовались три файла, контроль рабочих каталогов и повторная сверка байтов. Неверный хеш вызвал `EQUIPMENT_DIGEST_MISMATCH`, незнакомый XML с верным хешем вызвал `EQUIPMENT_SOURCE_UNSUPPORTED`. Прошли 710 тестов .NET в каждой конфигурации и 137 тестов Python.

## Что проверить в MachineCore

В локальном листинге MachineCore 19 в MachineData.cs есть два маршрута. Для IsMechanismSelectorConnector ветка resolvedSelectors вызывает LoadMechanismFromXML для вариантов с MechanismType и подключает механизм через FixedConnection. Явного применения TransformData в этой ветке не видно. Для остальных подготовленных соединителей вызывается MachineEquipmentData.ReadMechanineEquipmentSelectorData. В режиме MillingMachineBuilding этот метод отдельно читает шесть полей TransformData и устанавливает позу BaseNode. В Mechanism.GetNodeWorldD для подключённого узла участвует WorldD родительского крепления. Чтобы отличить пути, нужно снять Location.MatrixD основания, WorldD крепления и WorldD основания в одном опыте. Синтетический bench.xml служит только для разбора структуры и не содержит описания полноценного механизма.

Для дальнейшей независимой сверки согласована локальная точка (10, 30, 40) мм в каждом выходе после обёртки. Андрей предложил X = −580, Y = −310, Z = 0 мм и последовательность A от 0° до +90° с возвратом в 0°. В этой проверке не запускались MachineCore и CAM, не проверены знак движения, положение точки в Schema и результат снятия модуля.
