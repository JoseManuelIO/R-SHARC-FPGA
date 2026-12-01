# CartPole en ARA: comparación de profiling mínimo y detallado

Preparado el 2026-12-01. **No se han lanzado estas simulaciones en Héctor.** Se
preparan dos ejecuciones de los mismos dos pasos (`k=0,1`), ambas con RVV,
COLBLOCK, desenrollamiento de SLSQP y `memory64`. La única diferencia solicitada
es la instrumentación. Se conserva el calendario fijo y la referencia x86 de la
campaña anterior; no se realimenta el tiempo medido a la planta.

La ampliación de esta campaña añade dos comparaciones mínimas (escalar con
desenrollamiento/memory64 y DOT/AXPY RVV sin COLBLOCK) y una ejecución mínima
de 20 pasos. El lanzador conjunto, casos, contadores y límites están descritos
en [README_ARA_STUDY.md](README_ARA_STUDY.md). El modo `min` admite esas variantes;
`detail` sigue reservado al RVV completo de dos pasos.

## Medidas que enviará cada ejecución

| Configuración | MPC completo | Regiones internas |
|---|---|---|
| `CARTPOLE_ARA_PROFILE=min` | Dos lecturas de `mcycle`, diferencia por paso | Ninguna sonda; tampoco se leen instrucciones ni HPM |
| `CARTPOLE_ARA_PROFILE=detail` | `mcycle`, `minstret` y seis HPM del grupo A | Ciclos, instrucciones y llamadas acumuladas por paso |

En `detail`, los seis selectores globales son los siguientes. Son eventos de
CVA6, no contadores de utilización de las lanes de ARA.

| Registro | ID | Evento seleccionado |
|---|---|---|
| `mhpmcounter3` | 1 | Refills de I-cache |
| `mhpmcounter4` | 2 | Misses de lectura de D-cache (asignaciones MSHR en la configuración WT) |
| `mhpmcounter5` | 10 | Predicciones de salto incorrectas |
| `mhpmcounter6` | 14 | Ciclos con scoreboard lleno |
| `mhpmcounter7` | 15 | Ciclos sin instrucción válida en la salida de fetch |
| `mhpmcounter8` | 22 | Señal RAW contabilizada por el RTL; no todos los stalls |

Los eventos HPM se leen **solo alrededor del MPC completo**. No se envían HPM
por región, ni se puede atribuir el RAW global a un bucle con esta campaña. Las
señales no forman categorías excluyentes. `minstret` cuenta instrucciones
retiradas, no operaciones elementales ejecutadas por todas las lanes vectoriales.

Las diez regiones de `detail` son `lsq`, `h12`, `dot_scalar`, `axpy_scalar`,
`model_jac`, `dot_rvv`, `axpy_rvv`, `colblock`, `colblock_accum` y
`colblock_update`. Las ocho primeras proceden de Héctor. Las dos nuevas separan,
por bloque de columnas, la acumulación de productos y la actualización de la
matriz de COLBLOCK. La segunda incluye máscara, escalado y actualización del
pivote. No hay sondas dentro de cada iteración de los bucles de filas. El
`vsetvl` inicial y la gestión del bloque quedan en el padre `colblock`.

Las regiones son inclusivas: LSQ contiene H12 y H12 contiene sus kernels.
No sumar padres e hijos. Calcular el porcentaje de una región usando el MPC
de la **misma ejecución detallada**; no presentarlo como un reparto exacto del
tiempo de la ejecución mínima.

## Cambios exactos y procedencia

| Archivos | Cambio |
|---|---|
| `Makefile` | Importa el modo `rvv` de Héctor y añade el selector `none/min/detail`, con combinaciones válidas comprobadas y flags registrados. |
| `src/common/cva6_profile.h` | Conserva los modos anteriores; añade las dos regiones COLBLOCK, sincronización específica de ARA y paquete de esquema 5. |
| `src/cartpole/main.cpp` | Selecciona la medida mínima o detallada alrededor de `calculateControl`; exporta el paquete fuera del intervalo medido. |
| `src/cartpole/rvv/kernels.h` | Añade únicamente sondas condicionales y una dependencia de compilador entre las dos fases de COLBLOCK; conserva las operaciones matemáticas. |
| `scripts/patches/nlopt-rvv-dot-axpy.patch` | Recupera de Héctor la separación de DOT/AXPY escalares, DOT/AXPY RVV y COLBLOCK; sigue aplicándose después de `nlopt-regions.patch`. |
| `src/ara/` | Incorpora arranque, soporte bare-metal y testbench del port de Héctor; adapta `ara_bridge.hpp` a esquema 5 conservando esquema 4. |
| `scripts/build_cartpole_ara_{rvv,runner}.sh` | Integra los scripts de Héctor, usa el port versionado aquí y genera ELFs y runner separados para esta campaña. |
| `scripts/run_cartpole_ara_rvv.py` | Integra el lanzador de Héctor; valida modo/paquetes/resultados y conserva ELF, flags, comandos de compilación y hashes. |
| `scripts/run_closed_loop.py` | Recupera la integración de retardos que ya existía en Héctor; esta comparación no activa esa opción. |
| `scripts/run_cartpole_ara_precision.sh` | Compila ambos ELFs, comprueba el entorno, ejecuta `min` y después `detail` y compara los resultados. |
| `scripts/compare_ara_precision.py` | Exige mismo runner, referencia, calendario y resultados matemáticos exactos; calcula perturbación por paso y agregada. |
| `tests/ara_precision/` | Pruebas del puente, lectura de paquetes, comparación y equivalencia matemática de kernels instrumentados. |

No se cambia el algoritmo ni el RTL. Se integra lo recibido en
`Resultados_hector/fuentes_ara/`; esa carpeta y los resultados no necesitan
entrar en el commit. El runner nuevo se guarda en
`ara-34bd3bc/hardware/build/verilator-cartpole-precision`, separado del anterior.
Reutiliza el modelo Verilator ya generado en `hardware/build/verilator`: ese
modelo debe corresponder al RTL y configuración de la campaña (port de 2 lanes).

## Límite de medida y perturbación

Ambas ejecuciones usan `csrr vlenb; fence rw,rw` en los límites del MPC. En la
revisión de ARA fijada, el acceso a CSR vectorial espera a que ARA esté inactivo;
el fence completa las escrituras pendientes. La ejecución detallada usa además
esta frontera en los kernels vectoriales. La dependencia `+vr` obliga a producir
los vectores de acumulación antes de medir el cambio de fase de COLBLOCK.

Esta sincronización es específica de
[ARA 34bd3bc](https://github.com/pulp-platform/ara/blob/34bd3bc152421b4601a7bf3d6e8e91ffb545c99e/hardware/src/ara_dispatcher.sv)
y del [CVA6 fijado por Bender](https://github.com/pulp-platform/cva6/blob/99eac9a649001bdf5b8f9da52e0ca73d5c48db1c/core/acc_dispatcher.sv).
No es una garantía general de la ISA RVV. Se comprueba la revisión de ARA y se
rechazan cambios locales en `hardware/src` y `Bender.lock`. Los hashes guardados
identifican el runner usado; no certifican por sí solos que un modelo generado
antiguo esté actualizado. La comprobación temporal final queda pendiente del RTL
de Héctor; Spike solo valida aquí la funcionalidad.

`min` es una referencia de instrumentación mínima, no una ejecución sin ninguna
medida: conserva dos lecturas de ciclos y la frontera común de finalización.
En su captura binaria `instret=0` significa no medido; en `counters.json` se
exporta `instret: null`, `events: {}` y `regions: {}`. En ambos modos se envía
el esquema 5 de 952 bytes, fuera del intervalo del MPC.

La perturbación será `100 * (cycles_detail / cycles_min - 1)`. Incluye sondas,
serialización interna y cambios de compilación/disposición del binario; no se
resta una constante a cada región. Se comparan estados, controles, costes y
estados del solver entre ambas ejecuciones, además de la validación x86.
La conversión usa 625 MHz por defecto: 100 ms equivalen a 62.500.000 ciclos.
Es una frecuencia de análisis, no una frecuencia de FPGA demostrada ni una
opción de realimentación de retardo.

## Lanzamiento en Héctor tras actualizar el repositorio

Desde la ventana de tmux elegida, con el ARA y la referencia ya instalados:

```bash
cd ~/Repositorios/R-SHARC-FPGA
bash scripts/run_cartpole_ara_precision.sh
```

Se pueden indicar `ARA_ROOT`, `RISCV_PREFIX`, `PYTHON` y
`ARA_REFERENCE_ARCHIVE` si difieren de los valores de Héctor. El último apunta a
la carpeta `Implementacion_Ara_T01` con `manifest.json`, `referencias/F2-x86` y
`planta`. La carpeta de resultados se muestra al iniciar y puede pasarse como
primer argumento; debe ser nueva. No se sobrescriben resultados anteriores.
Los límites predeterminados son 1.000 millones de ciclos por ejecución y ocho
horas de tiempo de host, no por paso.

Resultados: `min/` y `detail/` contienen `run.json`, `capture.json`,
`counters.json`, `counters.csv`, `console.log`, ELF, manifiesto, configuración y
comandos de compilación. `comparison/comparison.{json,csv}` contiene la
comparación. Un `PASS` exige acabar los dos pasos y superar las comprobaciones;
no demuestra cumplimiento del periodo de muestreo.

## Parches y validación local

`ara-precision.patch` registra los cambios de código, pruebas y esta nota desde
el HEAD previo `19f7089`. También incluye la actualización del parche NLopt,
porque es una entrada de compilación. No incluye resultados ni los cuatro
parches acumulados regenerados por separado (`makefile.patch`, `main.cpp.patch`,
`cva6_profile.h.patch` y `run_closed_loop.py.patch`), cuya base histórica sigue
siendo `28359b8f72ef864c0e8770d5b15ef17983fa8a33`. Los parches son un registro;
al recibir el commit por Git no hay que aplicarlos de nuevo manualmente.

Validado localmente: compilación de ambos ELFs bare-metal; sin símbolos sin
resolver y dentro de la ventana de precarga; desensamblado de `min` con dos
lecturas `mcycle` y ninguna de instrucciones/HPM; pruebas del puente y del
comparador; 4.496.162 comprobaciones matemáticas exactas de los kernels con las
sondas detalladas en Spike. No se ha compilado ni ejecutado el runner real de
ARA localmente porque ese checkout/modelo está en Héctor.
