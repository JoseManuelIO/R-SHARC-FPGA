# Campaña de seguimiento: variantes de software y pasos costosos en ARA

Preparada el 2026-12-01. Se añaden las comparaciones de software y la trayectoria
larga a la pareja mínima/detallada ya preparada. No se ha ejecutado esta campaña
en el RTL de Héctor.

## Casos y contadores

Todos los casos usan desenrollamiento de SLSQP, `memory64`, el mismo modelo de
ARA de 2 lanes, planta, configuración y calendario fijo. El reloj de 625 MHz se
usa únicamente al convertir ciclos a tiempo en los informes.

| Directorio | Pasos | RVV DOT/AXPY | COLBLOCK | Medidas |
|---|---|---|---|---|
| `rvv-min` | 2 | Sí | Sí | Ciclos globales; dos lecturas `mcycle` |
| `rvv-detail` | 2 | Sí | Sí | Ciclos/instrucciones globales y de diez regiones; seis HPM globales |
| `scalar-min` | 2 | No | No | Ciclos globales; dos lecturas `mcycle` |
| `rvv-no-colblock-min` | 2 | Sí | No | Ciclos globales; dos lecturas `mcycle` |
| `rvv-long-min` | 20, `k=0..19` | Sí | Sí | Ciclos globales por paso; dos lecturas `mcycle` por MPC |

Los seis HPM de `rvv-detail` son los IDs **1, 2, 10, 14, 15 y 22**: refills de
I-cache, misses de lectura de D-cache, predicción de saltos incorrecta, scoreboard
lleno, frontend sin instrucción válida y señal RAW. Se leen alrededor del MPC
completo, **no por bucle**. Las diez regiones y los límites de interpretación
siguen siendo los de [README_ARA_PRECISION.md](README_ARA_PRECISION.md).

Los cuatro modos mínimos no leen `minstret` ni HPM ni acumulan regiones. En el
JSON se informa `instret: null` y eventos/regiones vacíos. Conservan la frontera
común de finalización `vlenb; fence rw,rw`, específica del ARA fijado. El arranque
del caso escalar habilita VS para acceder a ese CSR; el ELF escalar mantiene
RV64GC y no contiene instrucciones de cálculo ni cargas/almacenamientos RVV.

## Por qué veinte pasos

En los resultados A/B recibidos el máximo es **`k=19`, 199.984.350 ciclos**.
`k=4` y `k=5` son casi iguales (199.983.221 y 199.981.735). Los dos archivos de
captura A/B recibidos tienen el mismo hash: no se interpretan como evidencia
independiente. `scripts/ara_study_cases.json` conserva rutas, hashes y la selección.

Se reproduce desde `k=0` hasta `k=19`, manteniendo el controlador vivo y la
trayectoria. No se inicia directamente desde el estado físico de un paso
intermedio. Esta selección usa el coste escalar histórico; el paso más caro
en RVV puede ser otro. No equivale a explorar todas las condiciones iniciales
ni a demostrar un límite de peor caso.

La prueba larga genera primero una referencia x86 actual de 20 pasos. Se
validan sus hashes, fuentes y entorno, y sus dos primeros pasos frente a la
referencia archivada. Después se comparan todos los pasos RTL contra x86 con
los umbrales existentes. No se ignoran diferencias del solver ni de factibilidad.

## Lanzamiento en Héctor

Tras recoger el commit, ejecutar en la ventana de tmux elegida:

```bash
cd ~/Repositorios/R-SHARC-FPGA
.venv/bin/python -B scripts/run_cartpole_ara_study.py --suite all
```

Se compilan todos los ELFs y se comprueban todos los casos antes de empezar
RTL. Las cuatro pruebas cortas se ejecutan secuencialmente; se guarda su
resumen y a continuación se ejecuta la de 20 pasos. También se puede elegir
`--suite short` o `--suite long`. Evitar compilaciones simultáneas de las mismas
variantes en este checkout, pues comparten las carpetas de compilación.

`--prepare-only` compila y comprueba ELFs y referencia x86 sin construir el
runner ni lanzar RTL. No crea una ejecución reanudable: un lanzamiento normal
usa otra carpeta nueva y vuelve a comprobar la compilación.

La carpeta se anuncia como `STUDY_DIR=...`, por defecto bajo `build/ara-study/`.
Se puede fijar con `--out build/ara-study/mi-campana`; debe ser nueva. Las rutas
de ARA, toolchain y archivo de referencia se pueden indicar con `ARA_ROOT`,
`RISCV_PREFIX` y `ARA_REFERENCE_ARCHIVE`, o con sus argumentos explícitos.
La referencia archivada por defecto sigue siendo `~/plans/Implementacion_Ara_T01`.

Cada prueba corta tiene un límite de **8 horas de host y 1.000 millones de
ciclos en total**. La larga tiene un límite de **36 horas de host** y no impone
límite de ciclos (`-c 0`), para no truncarla con el entero de 32 bits del runner.
Son límites de parada, no predicciones. Se ajustan los de host mediante
`--short-timeout` y `--long-timeout`, en segundos. La campaña completa puede
consumir hasta 68 horas de simulación, más preparación; su terminación antes de
la reunión depende del rendimiento real y de la carga de Héctor.

## Resultados para la reunión

- `study.json`: matriz exacta, órdenes, hashes de ELF, estado de cada prueba y selección histórica.
- Cada caso: captura, log, contadores JSON/CSV, ELF, manifiesto, configuración y comandos de compilación.
- `summary-short/profiling.{json,csv}`: perturbación mínima frente a detallada.
- `summary-short/variants.{json,csv}`: reducción al añadir DOT/AXPY RVV y beneficio adicional de COLBLOCK, por paso y agregados.
- `summary-long/long.{json,csv}`: ciclos por paso, máximo observado, pasos que superan los 62.500.000 ciclos a 625 MHz, errores del solver y factibilidad.
- `reference/`: referencia x86 actual de la prueba larga y su manifiesto.

Las comparaciones cortas exigen resultados matemáticos exactos entre variantes,
mismo runner, calendario, entorno y referencia. Si fallan, se conservan las
capturas para revisar la causa antes de atribuir una aceleración. Los porcentajes
de reducción son condicionales a las otras optimizaciones activadas; no se suman.
El resumen corto queda guardado antes de empezar la prueba larga.

`PASS` significa ejecución y validación correctas. El informe del periodo de
muestreo y el estado del solver se consultan por separado. El máximo observado
en 20 pasos no es una demostración de WCET ni de estabilidad del lazo con retardos.

## Cambios mínimos y registro

- `Makefile`: permite profiling mínimo escalar; mantiene las restricciones de `detail`.
- `build_cartpole_ara_rvv.sh`: añade `scalar-unroll`, permite desactivar COLBLOCK y separa sus artefactos; habilita VS para la frontera común.
- `run_cartpole_ara_rvv.py`: valida las variantes nuevas y admite una referencia x86 actual para más de dos pasos. Añade COLBLOCK y desenrollamiento explícitos al manifiesto.
- `compare_ara_precision.py`: comparte la validación de evidencias con el nuevo comparador y verifica la configuración de COLBLOCK.
- `run_cartpole_ara_study.py`, `compare_ara_study.py` y `ara_study_cases.json`: preparación, ejecución secuencial y comparación de la matriz.
- `tests/ara_precision/test_study.py`: validación de la matriz, configuraciones incompatibles, referencias, plazos y diagnóstico del solver.

Los cambios nuevos desde `a3ef4c6` están registrados en `ara-study.patch`.
`makefile.patch` se actualiza contra su base histórica. El parche anterior
`ara-precision.patch` sigue documentando la primera etapa; no se aplica de nuevo
al recoger los commits por Git.

## Validación local

Compilan los cinco ELF bare-metal; se comprueban ISA, mailbox, símbolos y ventana
de precarga. Los cuatro modos mínimos contienen exactamente dos lecturas de
`mcycle` y ninguna de instrucciones/HPM. Pasan siete pruebas del puente,
comparadores y selección de casos; también la exportación JSON/CSV con datos de
prueba. DOT/AXPY sin COLBLOCK supera 4.496.162 comprobaciones matemáticas exactas
en Spike. Una prueba independiente verifica en Spike el arranque escalar con VS
y acceso al CSR de la frontera común; esto no valida la sincronización temporal
de ARA.

Se genera la referencia x86 de 20 pasos y se comprueba su prefijo con la captura
x86 recibida. Para esta comprobación local se reconstruyó un archivo de prueba
con esa captura y los umbrales de las comparaciones recibidas: el archivo original
`Implementacion_Ara_T01` y el modelo RTL permanecen en Héctor. El lanzamiento allí
comprueba el archivo original y el runner antes de iniciar las simulaciones.
