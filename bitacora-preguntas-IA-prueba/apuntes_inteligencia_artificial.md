---
title: Inteligencia Artificial
language: es
---

# Inteligencia Artificial

Apuntes de demostración escritos para Flashback. Cubren lo que preguntan las 51 preguntas del banco que los acompaña. Cada capítulo parte de un problema y explica qué idea lo resuelve y qué límite tiene esa idea. El recorrido va de los sistemas que buscan y razonan con símbolos a los que aprenden de ejemplos, porque los segundos se entienden mejor como respuesta a lo que los primeros no lograban. Conviene leer los capítulos en orden: el perceptrón prepara las redes multicapa, y la función de coste hace falta para entender el descenso de gradiente y, después, la retropropagación. El último capítulo trata las consecuencias de usar estos sistemas con personas.

## Capítulo 1 — Introducción

### Qué es un sistema inteligente

Un sistema de inteligencia artificial observa su entorno, decide y actúa con cierto grado de autonomía para alcanzar un objetivo. La definición habla de conducta y no de materia: el sistema puede ser solo un programa o estar dentro de un robot, y no se le exige conciencia. De ella se siguen tres rasgos. El primero es la autonomía, porque un entorno complejo presenta situaciones que nadie previó una a una. El segundo es el aprendizaje, que permite corregir la conducta con la experiencia. El tercero es la competencia especializada: un sistema puede superar a una persona en una tarea concreta y ser inútil en todas las demás.

### Nacimiento del campo y enfoques

El campo recibe su nombre en 1956, en el encuentro de verano de Dartmouth. Desde entonces conviven dos preguntas distintas. Una es si la máquina se parece a una persona, en su forma de pensar o en su forma de comportarse. La otra es si la máquina actúa bien, es decir, si elige la acción adecuada para su objetivo con la información que tiene. Este segundo enfoque se llama racional. No necesita imitar a nadie: un avión vuela sin batir las alas, y un programa puede resolver un problema por un camino que ninguna persona seguiría. Quien adopta el enfoque racional juzga el resultado; quien busca parecido humano juzga también el camino. Confundirlos lleva a discutir sin acuerdo posible.

### El test de Turing

Alan Turing propuso en 1950 sustituir la pregunta «¿puede pensar una máquina?», que nadie sabe medir, por un juego que sí se puede observar. Un juez conversa por escrito con dos interlocutores ocultos, una persona y una máquina, y debe averiguar cuál es cada uno. El canal escrito elimina pistas ajenas a la conversación, como la voz o el aspecto. Si el juez no logra distinguirlos de forma fiable, la conducta de la máquina es indistinguible de la humana en esa prueba. El test evalúa la conversación, no el mecanismo que la produce. Por eso superarlo no demuestra que haya comprensión, y fallarlo tampoco demuestra que no la haya: solo mide lo que se puede ver desde fuera.

### Símbolos, neuronas y la paradoja de Moravec

La aproximación simbólica representa el conocimiento con símbolos explícitos y lo manipula mediante reglas, de modo que cada paso puede leerse. La subsimbólica reparte lo aprendido entre muchos números, como los pesos de una red de neuronas, y no contiene reglas legibles. Cada una acierta donde la otra sufre. La paradoja de Moravec resume el contraste: lo que a una persona le cuesta esfuerzo consciente, como el cálculo o el ajedrez, resulta relativamente barato de programar, mientras que ver, caminar o agarrar un vaso exige una cantidad enorme de cómputo. La explicación habitual es que la evolución lleva millones de años puliendo los sentidos y muy pocos el razonamiento abstracto.

## Capítulo 2 — Búsqueda

### El espacio de estados

Un problema de búsqueda se describe con un estado inicial, unos operadores que transforman un estado en otro y una condición que reconoce la meta. El espacio de estados es el conjunto de todos los estados que se alcanzan desde el inicial aplicando secuencias de operadores. Casi nunca se construye entero, porque crece de forma exponencial con la profundidad; se va generando mientras se explora. Resolver el problema consiste en encontrar un camino desde el inicio hasta una meta, y las estrategias se diferencian en qué estado pendiente deciden mirar a continuación. Un mal criterio puede recorrer millones de estados inútiles antes de llegar a una meta que estaba a pocos pasos.

### Búsqueda en amplitud y en profundidad

La búsqueda en amplitud agota un nivel antes de pasar al siguiente. Por eso, si todos los pasos cuestan lo mismo, la primera solución que encuentra tiene el menor número de pasos. El precio es la memoria: debe conservar toda la frontera, que se multiplica en cada nivel. La búsqueda en profundidad sigue una rama hasta el final y retrocede cuando no puede continuar. Solo guarda el camino actual y las alternativas pendientes, así que normalmente necesita mucha menos memoria, pero puede entretenerse en una rama muy larga y devolver una solución peor. La búsqueda iterativa combina ambas: repite la profundidad con un límite creciente y así conserva la garantía sin guardar toda la frontera.

### Completitud, optimalidad y búsqueda bidireccional

Una estrategia es completa si encuentra una solución siempre que exista, bajo sus hipótesis. Es óptima si además la solución encontrada es la de menor coste. Son propiedades independientes: hallar algo no implica hallar lo mejor. La búsqueda bidireccional reduce el trabajo lanzando dos exploraciones, una desde el inicio y otra desde la meta, hasta que se encuentran a mitad de camino. Dos búsquedas de media profundidad cuestan mucho menos que una completa, pero hace falta conocer de antemano un estado objetivo concreto y saber recorrer los operadores al revés. En un rompecabezas de piezas se cumplen las dos condiciones; en ajedrez no, porque hay demasiadas posiciones finales posibles.

### Heurísticas, búsqueda avara y A*

Una heurística h(n) estima cuánto falta desde el estado n hasta la meta. La búsqueda avara elige siempre el estado con menor h(n) e ignora lo ya gastado, de modo que puede tomar un camino que parece cercano a la meta pero resultó caro. A* corrige ese defecto con f(n) = g(n) + h(n), donde g(n) es el coste acumulado desde el inicio hasta n. Para que A* sea óptimo en un árbol de búsqueda, la heurística debe ser admisible: nunca puede sobrestimar el coste mínimo que falta. Si exagerase, podría descartar justo el camino bueno. En un mapa de carreteras, la distancia en línea recta es admisible, porque ninguna carretera puede ser más corta que ella.

## Capítulo 3 — Sistemas basados en conocimiento

### Componentes de un sistema experto

Un sistema experto separa lo que se sabe de cómo se razona. La base de conocimiento guarda el saber general del dominio, por ejemplo qué síntomas acompañan a una avería. La base de hechos, o memoria de trabajo, guarda los datos del caso concreto que se está resolviendo y cambia en cada consulta. El mecanismo de razonamiento aplica el conocimiento general a esos hechos particulares e infiere conclusiones. Gracias a esta separación se puede corregir una regla sin tocar el motor, y usar el mismo motor en otro dominio con otra base de conocimiento. También permite explicar la respuesta: basta mostrar qué reglas se aplicaron y sobre qué hechos del caso.

### Reglas y encadenamiento

El conocimiento suele escribirse como reglas de producción: SI se cumple una condición, ENTONCES se ejecuta una acción o se añade un hecho. Hay dos formas de recorrerlas. El encadenamiento hacia delante parte de los hechos conocidos, dispara las reglas aplicables y repite con lo que va deduciendo; conviene cuando hay datos y no se sabe a dónde llevan. El encadenamiento hacia atrás parte de una hipótesis, como un diagnóstico, y comprueba las condiciones que la justificarían; conviene cuando hay pocas hipótesis y obtener cada dato cuesta. Un médico hace las dos cosas: primero reúne síntomas y, cuando sospecha una enfermedad, pide solo las pruebas que la confirmarían.

### Conflictos y refracción

En un ciclo de razonamiento pueden ser aplicables varias reglas a la vez, y el motor necesita un criterio para elegir una. Puede preferir la más específica, la que usa los hechos más recientes o la de mayor prioridad. Aparece además otro problema: si una regla se aplica y sus condiciones siguen siendo ciertas, volvería a ser aplicable en el ciclo siguiente y el sistema quedaría atrapado. El principio de refracción lo evita impidiendo que la misma regla se dispare otra vez con los mismos hechos. Si llegan hechos nuevos, la regla sí puede volver a actuar. Sin este principio, una regla como «si hay fiebre, anota fiebre alta» se repetiría para siempre sin aportar nada.

## Capítulo 4 — Representación del conocimiento

### Lógica proposicional y de predicados

La lógica proposicional trata cada enunciado como una pieza indivisible que es verdadera o falsa. Con ella no se puede expresar directamente que todos los elementos de una clase cumplen algo, porque carece de variables y cuantificadores: haría falta una proposición distinta para cada individuo. La lógica de predicados abre el enunciado y permite hablar de individuos, de sus propiedades y de relaciones entre ellos, con expresiones como «para todo» y «existe». Gana expresividad, pero el razonamiento automático se vuelve más costoso. Elegir una lógica es, por tanto, elegir cuánto se quiere poder decir a cambio de cuánto trabajo se acepta al deducir.

### Modus ponens y modus tollens

Las reglas de inferencia obtienen enunciados ciertos a partir de otros ciertos. Con el modus ponens, si se sabe que P implica Q y que P se cumple, se concluye Q. Con el modus tollens, si se sabe que P implica Q y que Q no se cumple, se concluye que P tampoco: de haberse cumplido P, tendríamos Q. Conviene no confundirlo con un error frecuente, que es deducir P a partir de Q. Que el suelo esté mojado no demuestra que haya llovido, porque alguien pudo haberlo regado. Ambas reglas dependen solo de la forma de los enunciados y no de su contenido, y eso es lo que permite que una máquina las aplique sin entender de qué tratan. Encadenarlas produce demostraciones largas.

### Conjuntos difusos y razonamiento no monótono

Muchos conceptos cotidianos no tienen un borde nítido. En un conjunto clásico, una persona es alta o no lo es; en un conjunto difuso pertenece en cierto grado, entre 0 y 1. Otra limitación de la lógica clásica es que añadir información nunca retira conclusiones. En la práctica sí ocurre: se supone que un ave vuela hasta que se sabe que es un pingüino. Las lógicas no monótonas permiten revisar conclusiones cuando llegan datos nuevos, lo que obliga a recordar en qué se apoyaba cada una para retirar también las que dependían de ella. Los dos mecanismos responden a problemas distintos: el primero trata la vaguedad de un concepto y el segundo, la falta de información.

### Redes semánticas

Una red semántica representa conceptos como nodos y relaciones como arcos con nombre. La relación «es un» une una subcategoría con otra más general y permite la herencia: si los mamíferos respiran por pulmones y la ballena es un mamífero, no hace falta escribir que la ballena respira por pulmones. Así cada propiedad se guarda una sola vez, en el concepto más general que la cumple. Las excepciones se anotan en el concepto particular y tienen preferencia sobre lo heredado, de modo que un caso raro no obliga a rehacer la jerarquía. Recorrer los arcos basta para responder preguntas que nadie escribió de forma explícita, y ahí está la utilidad de la estructura.

## Capítulo 5 — Neurona artificial y perceptrón

### El modelo de neurona

Una neurona artificial recibe varias entradas y multiplica cada una por un peso, que indica cuánto influye. Suma los resultados junto con un sesgo y obtiene la entrada neta z. Después aplica a z una función de activación, que produce la salida. En la neurona binaria de McCulloch y Pitts esa función es un escalón: la salida es 1 si z es mayor o igual que 0, y 0 en caso contrario. El sesgo desplaza el umbral, de forma que la neurona puede exigir más o menos evidencia antes de activarse. Todo lo que la neurona sabe está en sus pesos y en su sesgo. Aprender, para ella, no es más que encontrar valores adecuados para esos números a partir de ejemplos.

### Funciones de activación

El escalón decide, pero no informa de cuánto faltó para cambiar de decisión, y su derivada no sirve para ajustar pesos poco a poco. La sigmoide lo suaviza: transforma cualquier entrada en un valor continuo entre 0 y 1, útil como puntuación en clasificación. La función ReLU toma el máximo entre 0 y z, así que devuelve 0 cuando la entrada neta es negativa y deja pasar los valores positivos sin cambiarlos. Es barata de calcular y mantiene una pendiente constante en su parte positiva, lo que facilita entrenar redes con muchas capas. La elección depende del uso: sigmoide si la salida debe leerse como una puntuación, ReLU en las capas intermedias.

### Aprendizaje y límites del perceptrón

El perceptrón compara su salida con la deseada y corrige los pesos cuando falla. La tasa de aprendizaje η fija el tamaño de cada corrección. Con dos entradas, la frontera entre clases cumple w1·x1 + w2·x2 + b = 0, que es una recta. De ahí sale su límite: solo separa clases que una recta pueda dividir. La función XOR vale 1 cuando las entradas son distintas, y sus dos clases ocupan esquinas opuestas de un cuadrado. Ninguna recta deja cada clase a un lado, así que una sola capa no puede representarla. No es un problema de entrenamiento que se arregle con más ejemplos, sino de lo que el modelo es capaz de expresar.

## Capítulo 6 — Aprendizaje automático

### Qué significa aprender

Un programa aprende de la experiencia E en una tarea T, según una medida de rendimiento P, si su rendimiento en T mejora gracias a E. La definición obliga a concretar las tres cosas: sin medida no se puede afirmar que haya mejora. En el aprendizaje supervisado, la experiencia son ejemplos con la salida correcta asociada. En el no supervisado faltan esas etiquetas y se busca estructura en los datos. En el aprendizaje por refuerzo la señal son recompensas o penalizaciones por lo que hace el sistema, sin que nadie le indique cuál era la mejor acción. Un programa que solo guarda datos acumula experiencia, pero no aprende si su rendimiento sigue igual.

### Regresión y función de coste

Estimar el precio de una vivienda a partir de su superficie es un problema de regresión, porque se predice un número continuo; decidir si un correo es basura es clasificación, porque se elige una categoría. Para ajustar un modelo de regresión hay que medir cuánto se equivoca. El error cuadrático medio promedia los cuadrados de las diferencias entre predicción y valor real. Elevar al cuadrado impide que un error por exceso se cancele con otro por defecto, y además castiga mucho más un fallo grande que varios pequeños. El modelo elegido es el que hace mínimo ese promedio, y con ello ajustar se convierte en un problema de optimización con una respuesta comprobable.

### Descenso de gradiente

El gradiente de la función de coste apunta hacia donde el coste crece más deprisa. Por eso el descenso de gradiente mueve los parámetros en la dirección opuesta, a pasos cuyo tamaño fija la tasa de aprendizaje. Si la tasa es demasiado pequeña, el avance es lento. Si es demasiado grande, cada paso salta por encima del mínimo y el proceso puede oscilar o no converger. Al acercarse a un mínimo la pendiente se reduce, de modo que los pasos se acortan solos aunque la tasa no cambie. Es como bajar una montaña con niebla: no se ve el valle, pero la inclinación del suelo indica por dónde seguir. El método solo garantiza una bajada local, no el punto más bajo de todos.

### Regresión logística y sobreaprendizaje

La regresión logística sirve para clasificar. Calcula una combinación lineal de las entradas y le aplica la función sigmoide, con lo que obtiene un valor entre 0 y 1 que se interpreta como la probabilidad de pertenecer a una clase. Todo modelo corre el riesgo del sobreaprendizaje: ajustarse tanto a los ejemplos de entrenamiento que memoriza su ruido y falla con datos nuevos. Se detecta reservando datos que no se usan al entrenar. Si el error de entrenamiento baja mientras el de esos datos sube, el modelo está memorizando. Más datos, un modelo más simple o una penalización a los pesos grandes ayudan a evitarlo.

## Capítulo 7 — Redes multicapa

### Por qué añadir capas

Una sola neurona traza una frontera recta. Si se combinan varias en una capa oculta y otra neurona reúne sus salidas, la red puede formar regiones con fronteras no lineales. XOR se resuelve así: una neurona oculta detecta que hay al menos una entrada activa, otra detecta que lo están las dos, y la salida exige la primera sin la segunda. La activación debe ser no lineal. Componer funciones lineales da otra función lineal, de modo que sin ella cien capas equivaldrían a una sola. La primera capa transforma los datos en una representación nueva, y en ella el problema que no se podía separar con una recta sí se puede separar. Cada capa adicional repite esa idea.

### Retropropagación del error

En la capa de salida el error se mide directamente, pero para una neurona oculta nadie indica qué valor debía dar. La retropropagación lo deduce: propaga el error desde la salida hacia atrás y calcula cuánto contribuyó cada peso. Una neurona oculta alimenta a varias de la capa siguiente, así que su responsabilidad suma lo que influyó en todas ellas. El cálculo es la regla de la cadena aplicada a una composición de funciones, y por eso se necesitan las derivadas de las activaciones. Con esos gradientes se actualizan los pesos de todas las capas. Calcularlos todos a la vez, reutilizando resultados de la capa siguiente, es lo que hace viable entrenar redes grandes.

### Interpretabilidad

En un sistema de reglas se puede preguntar qué regla llevó a una conclusión. En una red profunda la decisión surge de patrones repartidos entre una cantidad enorme de pesos y activaciones, y ninguno de ellos significa nada por separado. Por eso cuesta explicar por qué rechazó un crédito o señaló una radiografía. La dificultad no es solo académica: sin explicación es más difícil descubrir que el modelo se apoya en un dato irrelevante o injusto, y la persona afectada apenas puede discutir el resultado. Existen técnicas que estiman qué entradas pesaron más en una decisión concreta, pero ofrecen una aproximación y no la razón exacta por la que el modelo respondió así.

## Capítulo 8 — Repercusiones éticas

### Riesgos y decisiones automáticas

Un sistema que actúa sobre personas puede dañarlas. Puede invadir su privacidad al reunir y cruzar datos, comprometer su seguridad física cuando controla una máquina y afectar a su seguridad psicológica cuando manipula o vigila. El vehículo autónomo plantea un dilema más: si un accidente es inevitable, alguien debe haber decidido antes qué criterio seguir, por ejemplo proteger a los ocupantes o reducir el número de víctimas. Programarlo convierte una reacción instintiva en una decisión deliberada, y obliga a preguntar quién la toma y quién responde por ella. Por eso conviene fijar esos criterios antes de poner el sistema en marcha, y no después del primer daño.
