# Vectorización de CartPole: DOT, AXPY, COLBLOCK y memoria

Se estudian DOT (L50) y AXPY (L60) de `h12_`, y el kernel COLBLOCK que aplica la transformación a varias columnas. Se reutilizan las implementaciones FP64 ordenadas de R-SHARC, con alternativa escalar y activación por flags. La ampliación acordada incorpora `memcpy`/`memset` escalares de 64 bits y un selector de desenrollamiento de SLSQP; mantiene el algoritmo, los datos y las sondas del MPC.

Actualizado: 30 de noviembre de 2026. El plan inicial excluía COLBLOCK: el usuario autorizó después incorporarlo. DOT/AXPY/COLBLOCK y su validación funcional están completados. La integración de memoria y las cuatro variantes están completadas y validadas en Spike. Las dos variantes escalares, el runner del grupo A y la referencia x86 están preparados para dos pasos en Verilator; no se ha ejecutado RTL en esta ampliación. La medición vectorial en RTL está pendiente de hardware compatible.

## 1. Cambios ya realizados

- `src/cartpole/rvv/kernels.h`: kernels históricos DOT ordenado (`vfredosum`), AXPY con multiplicación y suma separadas, y COLBLOCK. No se usa fast-math ni FMA para cambiar la política numérica.
- `scripts/patches/nlopt-rvv-dot-axpy.patch`: llamadas protegidas por flags sobre una copia de NLopt en `build/`, después de `nlopt-regions.patch`. Se conserva la ruta escalar y el umbral DOT/AXPY de 16 elementos.
- COLBLOCK conserva la selección histórica: modo 2, icv=1, iue=80, ice=85/170, al menos 16 columnas y 16 elementos. CP_H12 incluye COLBLOCK; CP_DOT y CP_AXPY miden la alternativa cuando no se selecciona COLBLOCK.
- `Makefile`: `CARTPOLE_RVV=0|1` y `CARTPOLE_COLBLOCK=0|1`, desactivados por defecto; COLBLOCK requiere RVV. Solo SLSQP se compila con RV64GCV. El resto conserva RV64GC y FP estricto.
- `start.S`: habilitación de VS/FS y fcsr para RVV. `run_closed_loop.py`: ISA seleccionada desde la configuración, Zicntr y rechazo de un ELF RVV en el runner CVA6 escalar.
- Pruebas en `tests/cartpole_rvv/`, destino `check-cartpole-rvv`, configuración y parches reproducibles. No se modifica `external/`.

## 2. Evidencia obtenida antes de la ampliación

Todos estos resultados son instrucciones funcionales en Spike, no latencia física de CVA6. VLEN=256, FP64. Las campañas de 64 pasos escalar/RVV tienen entradas y resultados matemáticos disponibles bit a bit iguales.

| Variante | Instrucciones, 64 pasos | Reducción frente a su escalar actual |
|---|---:|---:|
| Escalar actual con desenrollamiento | 5.889.845.719 | referencia |
| DOT + AXPY | 4.423.485.355 | 24,8964 % |
| DOT + AXPY + COLBLOCK | 3.621.678.055 | 38,5098 % |

Se han validado 4.496.162 comparaciones de kernels y 128 casos H12 por configuración de COLBLOCK. Los informes están en `build/rvv-dot-axpy/validation64/`, `build/rvv-colblock/validation/` y `build/rvv-colblock/validation64/`.

### Comparación histórica controlada

`build/rvv-colblock/historical-comparison/report.json` registra diez variantes, cada una con las mismas 64 entradas congeladas y resultados numéricos disponibles idénticos. Los experimentos cambian solo flags de SLSQP o enlazan el objeto histórico de memoria. No son nuevas medidas RTL.

| Condiciones iguales dentro de cada pareja | Escalar | RVV con COLBLOCK | Reducción RVV |
|---|---:|---:|---:|
| Flags actuales, libc actual | 5.889.845.719 | 3.621.678.055 | 38,5098 % |
| Desenrollamiento actual, memoria64 histórica | 5.071.881.476 | 2.803.713.812 | 44,7204 % |
| Sin desenrollamiento en SLSQP, flags históricos aproximados y memoria64 | 6.054.600.179 | 3.013.101.280 | 50,2345 % |

La última fila también permite copias vectoriales generadas por el compilador fuera de H12, al usar estrategia stringop automática. Las nuevas variantes mantendrán `-mstringop-strategy=scalar` para aislar los kernels explícitos; por eso no deben prometer reproducir exactamente esa cifra.

El 50,054 % histórico empleaba otra secuencia de entradas, metadatos y memoria optimizada. Los cuerpos de los tres kernels coinciden con el histórico; H12 produce bytes idénticos al compilar con flags equivalentes. La memoria64 ahorra 817.964.243 instrucciones en ambas variantes actuales. Comparar escalar sin desenrollamiento y RVV con desenrollamiento, ambos con memoria64, da 53,6928 % de reducción conjunta; no es una ganancia atribuible solo a RVV.

## 3. Ampliación autorizada: cambios mínimos

1. Recuperar el cuerpo de `memcpy` y `memset` de `R-SHARC/baremetal/cartpole/first_step_pair/memory_candidate.c` en `src/baremetal/memory64.c`, con procedencia documentada. Son rutinas escalares con palabras de 8 bytes naturalmente alineadas, prefijos y colas byte a byte. No sustituir `memmove`: memcpy conserva su contrato sin solapamiento.
2. Añadir `CARTPOLE_MEMORY64=0|1` (por defecto 0). Enlazar el nuevo objeto únicamente en CartPole bare metal y antes de libc, sin tocar ACC. Compilarlo con RV64GC, O2, `-fno-builtin` y `-fno-tree-loop-distribute-patterns` para impedir llamadas recursivas generadas por el compilador. Rechazar su activación con perfil x86.
3. Añadir `CARTPOLE_SLSQP_UNROLL=0|1` (por defecto 1). Mantener los flags globales actuales de NLopt y, con 0, añadir `-fno-unroll-loops` solo a SLSQP mediante propiedad de fuente en CMake. Los demás objetos conservan sus flags. Verificar las opciones efectivas y el desensamblado; no afirmar que desaparezca todo desenrollamiento que O2 pudiera hacer por otras heurísticas.
4. Registrar ambos selectores y flags efectivos en `build-config.txt`. Cambiar opciones debe reconstruir el binario afectado; usar directorios diferentes para conservar las comparativas.
5. Recuperar pruebas de memoria con longitudes, alineaciones independientes, colas, valores de memset, bytes centinela y límites de páginas. Ejecutarlas nativamente con sanitizadores y directamente en RV64GC. Revisar que el objeto no llama a memcpy/memset ni introduce RVV.
6. Repetir dos y después 64 pasos, comprobando controles, costes, estados del solver, factibilidad y trayectoria. Comparar instrucciones por paso y totales. No relajar tolerancias ni comprobación de hashes para aceptar resultados antiguos.
7. Actualizar los parches acumulados y añadir los de archivos nuevos. Comprobar su aplicación exacta sobre sus bases documentadas con fuzz=0. El código debe compilar sin depender del repositorio hermano ni del objeto histórico.

## 4. Matriz acordada: referencia y tres variantes nuevas

Se conserva COLBLOCK en las dos variantes RVV. Las cuatro usan el mismo perfil de sondas y los mismos datos; se recomiendan dos pasos para la primera medida RTL. Las opciones se pasan explícitamente y los resultados se guardan en directorios distintos.

| Nombre/directorio | RVV | COLBLOCK | MEMORY64 | SLSQP_UNROLL | Plataforma de ejecución disponible |
|---|---:|---:|---:|---:|---|
| baseline | 0 | 0 | 0 | 1 | Spike y CVA6/Verilator escalar |
| scalar-memory64 | 0 | 0 | 1 | 1 | Spike y CVA6/Verilator escalar |
| rvv-no-unroll-memory64 | 1 | 1 | 1 | 0 | Spike; RTL RVV compatible pendiente |
| rvv-unroll-memory64 | 1 | 1 | 1 | 1 | Spike; RTL RVV compatible pendiente |

Comparaciones: baseline frente a scalar-memory64 aísla memoria; scalar-memory64 frente a rvv-unroll-memory64 aísla los kernels RVV/COLBLOCK; las dos variantes RVV aíslan el selector de desenrollamiento de SLSQP. Baseline frente a cada variante muestra el efecto conjunto. No sumar porcentajes ni mezclar bases.

### Validación de la integración completada

Las cuatro variantes nuevas se han compilado desde las fuentes del repositorio, sin enlazar el objeto histórico. Han terminado 64 pasos en lazo cerrado con entradas y todos los campos matemáticos disponibles bit a bit idénticos. Informe: `build/memory64-integration/report.json`; detalle por paso: `build/memory64-integration/per_step.csv`.

| Variante actual integrada | Instrucciones, 64 pasos |
|---|---:|
| baseline | 5.889.845.719 |
| scalar-memory64 | 5.071.881.476 |
| rvv-no-unroll-memory64 | 3.014.753.119 |
| rvv-unroll-memory64 | 2.803.713.812 |

La variante sin desenrollamiento actual conserva stringops escalares fuera de H12: por eso usa 1.651.839 instrucciones más que el experimento histórico aproximado de la sección 2. La nueva comparación RVV con/sin desenrollamiento aísla ese selector: 7,0002 % menos instrucciones al activarlo.

Pruebas superadas: memoria nativa ASan/UBSan y páginas protegidas (156.848 casos; detección de fugas deshabilitada por el entorno ptrace), memoria en Spike RV64GC (107.600 casos), kernels/H12 sin desenrollamiento (4.496.162 comparaciones exactas, 128 casos H12, 12 elegibles COLBLOCK), símbolos sin resolver ausentes, flags por fuente y reproducción exacta de parches con fuzz=0. memcpy/memset generan los mismos bytes de funciones que los históricos. El rechazo de RVV en el runner escalar permanece comprobado.

### Preparación y ejecución reproducible

Configurar `RISCV_PREFIX` y `SPIKE` con las herramientas instaladas en cada equipo. Estos comandos reconstruyen las variantes desde fuentes; los artefactos de `build/` y sus rutas absolutas locales no se transfieren mediante Git.

```bash
while read -r name rvv colblock memory64 unroll; do
  make cartpole PROFILE=spike CARTPOLE_STEPS=64 \
    CARTPOLE_PROFILE_GROUP=A CARTPOLE_PROFILE_REGIONS=off \
    BUILD_DIR="build/comparativa/spike/$name" \
    CARTPOLE_RVV="$rvv" CARTPOLE_COLBLOCK="$colblock" \
    CARTPOLE_MEMORY64="$memory64" CARTPOLE_SLSQP_UNROLL="$unroll"
done <<'VARIANTES'
baseline 0 0 0 1
scalar-memory64 0 0 1 1
rvv-no-unroll-memory64 1 1 1 0
rvv-unroll-memory64 1 1 1 1
VARIANTES
```

Para ejecutar una fila en Spike, usar los mismos argumentos con `run-cartpole-current` y `CARTPOLE_REFERENCE=`; los resultados quedan en su subdirectorio `cartpole/64/results`. No se reutilizan capturas de un árbol distinto como referencias actuales.

Las dos filas escalares ya están compiladas localmente para Verilator con 2 pasos, grupo A y regiones internas off: se conservan ciclos, instrucciones y eventos HPM globales (incluido RAW), sin sondas de funciones. Se reconstruyen en Héctor así:

```bash
for memory64 in 0 1; do
  name=baseline
  if [ "$memory64" = 1 ]; then name=scalar-memory64; fi
  make cartpole PROFILE=verilator CARTPOLE_STEPS=2 \
    CARTPOLE_PROFILE_GROUP=A CARTPOLE_PROFILE_REGIONS=off \
    BUILD_DIR="build/comparativa/verilator/$name" \
    CARTPOLE_RVV=0 CARTPOLE_COLBLOCK=0 CARTPOLE_MEMORY64="$memory64" \
    CARTPOLE_SLSQP_UNROLL=1
done
```

Antes de ejecutarlas en otro equipo, generar la referencia y preparar el runner del mismo grupo. `CVA6_TB` y `CVA6_BUILD` deben apuntar al testbench y build donantes de ese equipo:

```bash
make run-cartpole-current PROFILE=x86 CARTPOLE_STEPS=2 \
  BUILD_DIR=build/comparativa/x86/baseline \
  CARTPOLE_RVV=0 CARTPOLE_COLBLOCK=0 CARTPOLE_MEMORY64=0 CARTPOLE_SLSQP_UNROLL=1 \
  CARTPOLE_PROFILE_GROUP=A CARTPOLE_PROFILE_REGIONS=off

make prepare-cartpole-runner CARTPOLE_PROFILE_GROUP=A \
  CVA6_TB="$CVA6_TB" CVA6_BUILD="$CVA6_BUILD" \
  CVA6_RUNNER_DIR="$PWD/build/comparativa/cva6-runner-A"
```

Para lanzar cada escalar, usar su misma orden de compilación sustituyendo `cartpole` por `run-cartpole-current` y añadir:

```bash
CVA6_RUNNER="$PWD/build/comparativa/cva6-runner-A/Variane_testharness" \
CARTPOLE_REFERENCE="$PWD/build/comparativa/x86/baseline/cartpole/2/results/capture.json"
```

El runner y la referencia ya se han preparado localmente; no se han lanzado esas simulaciones. Conservar directorios separados y el mismo modo de sondas en las comparaciones. Para más pasos, regenerar tanto la referencia como los ELF con el mismo número de pasos.

Un ELF compilado con `PROFILE=verilator CARTPOLE_RVV=1` no implica hardware RVV. El lanzador actual lo rechaza antes de iniciar la planta. Las dos filas RVV están preparadas y validadas para Spike; su ejecución en Verilator requiere la siguiente fase de hardware.

## 5. Siguiente fase: ciclos físicos y criterio de cierre

Seleccionar RTL con RVV FP64 que soporte reducción ordenada, accesos strided, VL y arranque. Comprobar VLEN/ELEN, canal, CSR de bypass específico, memoria y frontera de finalización de operaciones vectoriales. Esta integración es independiente de las optimizaciones de software.

En el mismo hardware vectorial medir primero la referencia escalar y después las variantes vectoriales, con iguales entradas y sondas. Empezar por ciclos globales, después atribución por regiones y eventos cuyo significado se haya verificado. Un contador RAW escalar no describe todos los bloqueos de una unidad vectorial.

A 500 MHz: `ms = ciclos / 500000`. Con sampling de 100 ms, el presupuesto es 50 millones de ciclos por paso. Menos instrucciones en Spike no demuestra cumplir ese presupuesto. La fase software se cierra con selección reproducible, paridad funcional, pruebas y parches; la aceleración física requiere esa siguiente fase RTL.
