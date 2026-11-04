# Banco de preguntas — Inteligencia Artificial

**51 preguntas MCQ** basadas en los 8 capítulos del documento adjunto. Cada pregunta incluye 5 distractores.

Formato JSON del banco: `flashback-ia-preguntas.json`.

## Capítulo 1

### 1. ¿Cuál es un rasgo central de los sistemas de inteligencia artificial según la definición citada en los apuntes?

- **Respuesta correcta:** Analizar su entorno y actuar con cierta autonomía para alcanzar objetivos
- Distractor: Poseer conciencia de su propia existencia
- Distractor: Imitar siempre el razonamiento humano
- Distractor: Necesitar un robot físico
- Distractor: Resolver únicamente problemas matemáticos
- Distractor: Operar siempre sin datos del entorno
- **Explicación:** La definición recoge análisis del entorno, acciones y un grado de autonomía orientado a objetivos.

### 2. ¿Cuál de estas capacidades se presenta como característica de un sistema inteligente?

- **Respuesta correcta:** Aprender y desenvolverse autónomamente en entornos complejos
- Distractor: Utilizar exclusivamente reglas simbólicas
- Distractor: Tener una cantidad fija de instrucciones
- Distractor: Memorizar todas las respuestas previamente
- Distractor: Requerir intervención humana en cada paso
- Distractor: Evitar cualquier especialización
- **Explicación:** Los apuntes destacan autonomía en entornos complejos, aprendizaje y competencia especializada.

### 3. ¿En qué año se sitúa el nacimiento formal de la inteligencia artificial como campo?

- **Respuesta correcta:** 1956
- Distractor: 1943
- Distractor: 1950
- Distractor: 1957
- Distractor: 1969
- Distractor: 1980
- **Explicación:** Los apuntes sitúan el nacimiento formal de la IA en 1956.

### 4. ¿Qué caracteriza al enfoque de la IA centrado en el comportamiento racional?

- **Respuesta correcta:** Resolver problemas mediante acciones adecuadas sin necesidad de imitar a las personas
- Distractor: Reproducir fielmente el funcionamiento biológico de cada neurona
- Distractor: Superar exclusivamente pruebas de conversación humana
- Distractor: Copiar los procesos mentales introspectivos
- Distractor: Programar solo mediante lógica proposicional
- Distractor: Evitar la evaluación del resultado de las acciones
- **Explicación:** El enfoque racional se interesa por resolver el problema, no por reproducir necesariamente el pensamiento o comportamiento humano.

### 5. ¿Qué debe determinar el juez en la formulación del test de Turing descrita en los apuntes?

- **Respuesta correcta:** Cuál de sus interlocutores es la máquina y cuál es el humano
- Distractor: Cuál de los interlocutores calcula más rápido
- Distractor: Cuál de los interlocutores tiene mayor memoria física
- Distractor: Qué algoritmo de búsqueda emplea cada interlocutor
- Distractor: Qué interlocutor conoce más lenguajes de programación
- Distractor: Qué sistema dispone de una GPU
- **Explicación:** El juez se comunica con una máquina y un humano sin señales externas y trata de distinguirlos.

### 6. ¿Qué distingue fundamentalmente la aproximación simbólica frente a la subsimbólica?

- **Respuesta correcta:** Representa y manipula símbolos explícitos mediante reglas o programas
- Distractor: Se inspira necesariamente en circuitos neuronales
- Distractor: Solo acepta imágenes como entrada
- Distractor: Siempre aprende a partir de datos etiquetados
- Distractor: No permite representar relaciones lógicas
- Distractor: Se limita al aprendizaje por refuerzo
- **Explicación:** La IA simbólica modela conocimiento y procesos mediante símbolos; la subsimbólica suele inspirarse en redes de neuronas.

### 7. ¿Qué sostiene la paradoja de Moravec?

- **Respuesta correcta:** Que ciertas habilidades sensoriales y motoras resultan computacionalmente más difíciles que parte del razonamiento consciente
- Distractor: Que toda tarea fácil para humanos es fácil para máquinas
- Distractor: Que el razonamiento formal es siempre el mayor reto computacional
- Distractor: Que los robots carecen de sensores suficientes
- Distractor: Que la inteligencia artificial solo puede resolver tareas motrices
- Distractor: Que el coste de calcular depende exclusivamente de la memoria
- **Explicación:** La paradoja contrapone tareas intuitivas sensorimotoras, costosas computacionalmente, con razonamientos conscientes relativamente fáciles de formalizar.

## Capítulo 2

### 8. En un problema de búsqueda, ¿qué representa el espacio de estados?

- **Respuesta correcta:** El conjunto de estados alcanzables desde el inicial aplicando secuencias de operadores
- Distractor: Solo los estados que cumplen la meta
- Distractor: Una lista de heurísticas disponibles
- Distractor: Las soluciones ordenadas por coste
- Distractor: Las acciones prohibidas del problema
- Distractor: La memoria física consumida por el algoritmo
- **Explicación:** El espacio de estados reúne todas las configuraciones alcanzables mediante operaciones desde la inicial.

### 9. ¿Qué garantiza una búsqueda en amplitud cuando todas las transiciones tienen el mismo coste y existe solución?

- **Respuesta correcta:** Encontrar una solución con el menor número de pasos
- Distractor: Explorar solo una rama cada vez
- Distractor: Utilizar siempre menos memoria que profundidad
- Distractor: Encontrar la solución con mayor profundidad
- Distractor: Explorar únicamente estados evaluados por heurística
- Distractor: Evitar registrar estados visitados en todos los problemas
- **Explicación:** BFS examina primero niveles menos profundos; con coste uniforme por paso, la primera meta tiene profundidad mínima.

### 10. ¿Cuál es la principal ventaja de la búsqueda en profundidad frente a la amplitud que subrayan los apuntes?

- **Respuesta correcta:** Necesita normalmente menos memoria para mantener la exploración
- Distractor: Siempre encuentra una solución óptima
- Distractor: Examina antes los estados de menor coste
- Distractor: Es completa incluso en espacios infinitos sin precauciones
- Distractor: No necesita una condición de parada
- Distractor: Elimina la necesidad de operadores
- **Explicación:** La profundidad almacena esencialmente el camino y alternativas pendientes, en lugar de toda la frontera por niveles.

### 11. ¿Qué propiedad define una estrategia de búsqueda completa?

- **Respuesta correcta:** Que encuentra una solución si existe, bajo las hipótesis de la estrategia
- Distractor: Que encuentra siempre la solución más barata
- Distractor: Que visita cada estado exactamente una vez
- Distractor: Que utiliza memoria constante
- Distractor: Que opera sin condiciones de parada
- Distractor: Que la heurística nunca sobreestima el coste
- **Explicación:** Completitud y optimalidad son propiedades diferentes: la primera se refiere a encontrar alguna solución.

### 12. ¿Qué requisito práctico destaca el material para poder realizar una búsqueda bidireccional?

- **Respuesta correcta:** Disponer de un estado objetivo desde el que iniciar la búsqueda inversa
- Distractor: Conocer el coste de todos los caminos posibles
- Distractor: Que todas las aristas tengan peso negativo
- Distractor: Disponer necesariamente de una heurística admisible
- Distractor: Que el factor de ramificación sea uno
- Distractor: Que el grafo sea un árbol binario
- **Explicación:** La búsqueda bidireccional avanza desde inicio y objetivo y busca el encuentro de ambas exploraciones.

### 13. En la función de evaluación f(n) = g(n) + h(n), ¿qué representa g(n)?

- **Respuesta correcta:** El coste acumulado desde el estado inicial hasta n
- Distractor: La estimación del coste desde n hasta la meta
- Distractor: La profundidad máxima permitida
- Distractor: El número de nodos en memoria
- Distractor: El factor de ramificación
- Distractor: La probabilidad de que n sea meta
- **Explicación:** g(n) es el coste conocido del camino recorrido; h(n) estima el coste restante.

### 14. ¿Cuál es la característica de la búsqueda avara descrita en los apuntes?

- **Respuesta correcta:** Escoger según la estimación heurística h(n), ignorando el coste previo g(n)
- Distractor: Minimizar exclusivamente la cantidad de nodos en memoria
- Distractor: Utilizar siempre f(n)=g(n)+h(n)
- Distractor: Evitar las funciones heurísticas
- Distractor: Expandir estados en orden creciente de g(n)
- Distractor: Recorrer necesariamente todo el grafo
- **Explicación:** La búsqueda avara atiende a h(n); puede escoger un camino prometedor desde allí pero caro desde el inicio.

### 15. Para minimizar el coste, ¿cuándo es admisible una heurística h(n)?

- **Respuesta correcta:** Cuando nunca sobreestima el coste mínimo real que falta hasta la meta
- Distractor: Cuando nunca subestima el coste mínimo real
- Distractor: Cuando coincide necesariamente con el coste real
- Distractor: Cuando es siempre cero en todos los estados
- Distractor: Cuando crece con el número de nodos explorados
- Distractor: Cuando su valor es siempre mayor que g(n)
- **Explicación:** Una heurística optimista constituye un límite inferior del coste restante, propiedad utilizada para justificar optimalidad en A*.

## Capítulo 3

### 16. ¿Qué componente almacena los datos concretos del caso que un sistema experto está resolviendo?

- **Respuesta correcta:** La base de hechos o memoria de trabajo
- Distractor: La base de conocimiento general
- Distractor: El mecanismo de inferencia
- Distractor: El conjunto de reglas del dominio exclusivamente
- Distractor: El módulo de preentrenamiento neuronal
- Distractor: La función heurística de búsqueda
- **Explicación:** La base de hechos contiene información específica y cambiante del caso tratado.

### 17. ¿Qué contiene principalmente la base de conocimiento de un sistema experto?

- **Respuesta correcta:** Conocimiento general y utilizable para resolver problemas del dominio
- Distractor: Solo los datos observados del paciente actual
- Distractor: Las respuestas ya dadas por el usuario
- Distractor: El estado de la interfaz gráfica
- Distractor: Las conexiones físicas entre sensores
- Distractor: Una copia de todos los cálculos intermedios
- **Explicación:** La base de conocimiento representa saber del dominio; los hechos son particulares del caso.

### 18. ¿Qué función desempeña el mecanismo de razonamiento de un sistema experto?

- **Respuesta correcta:** Aplicar conocimiento general a hechos particulares para inferir conclusiones
- Distractor: Reemplazar las reglas por datos aleatorios
- Distractor: Convertir conocimiento experto en hardware
- Distractor: Almacenar exclusivamente resultados históricos
- Distractor: Seleccionar el modelo de GPU apropiado
- Distractor: Reducir el tamaño de una imagen antes de analizarla
- **Explicación:** El razonamiento automático combina hechos y reglas para obtener conclusiones.

### 19. ¿Cuál de estas expresiones representa la estructura típica de una regla de producción?

- **Respuesta correcta:** SI se cumple una condición, ENTONCES ejecutar una acción o derivar un hecho
- Distractor: MIENTRAS no exista meta, ordenar todos los hechos por fecha
- Distractor: PARA cada usuario, reiniciar todas las reglas
- Distractor: SUMAR los hechos y DIVIDIR por el número de reglas
- Distractor: ORDENAR el conocimiento por coste heurístico
- Distractor: ELEGIR aleatoriamente un consecuente sin condición
- **Explicación:** Los apuntes formulan las reglas de producción como SE situación ENTÓN acción.

### 20. ¿Qué caracteriza al encadenamiento hacia delante?

- **Respuesta correcta:** Parte de hechos conocidos y aplica reglas para derivar nuevas conclusiones
- Distractor: Parte siempre de una hipótesis y busca demostrar sus premisas
- Distractor: Solo funciona con redes neuronales
- Distractor: Elimina la base de hechos al aplicar una regla
- Distractor: No necesita comprobar antecedentes
- Distractor: Sustituye reglas por estimaciones numéricas
- **Explicación:** Es un razonamiento guiado por datos: los hechos activan reglas y sus consecuencias pueden activar otras.

### 21. En un sistema de diagnóstico, ¿qué describe mejor el encadenamiento hacia atrás?

- **Respuesta correcta:** Partir de un diagnóstico hipotético y comprobar las condiciones que lo justificarían
- Distractor: Generar todos los diagnósticos posibles antes de recibir datos
- Distractor: Clasificar pacientes según sus imágenes
- Distractor: Aplicar reglas sin un objetivo final
- Distractor: Descartar automáticamente toda regla con dos antecedentes
- Distractor: Calcular primero la distancia euclídea entre pacientes
- **Explicación:** Es razonamiento dirigido por una meta: para demostrarla se verifican las premisas de las reglas pertinentes.

### 22. ¿Para qué se emplea el principio de refracción en el razonamiento mediante reglas?

- **Respuesta correcta:** Para impedir aplicar reiteradamente la misma regla sobre las mismas condiciones
- Distractor: Para hacer que toda regla sea irreversible
- Distractor: Para descartar todas las reglas conflictivas
- Distractor: Para elegir siempre la regla más antigua
- Distractor: Para asegurar la optimalidad de una búsqueda A*
- Distractor: Para reemplazar los hechos por probabilidades
- **Explicación:** El principio de refracción evita repeticiones improductivas de una misma activación.

## Capítulo 4

### 23. ¿Qué limitación de expresividad de la lógica proposicional destacan los apuntes?

- **Respuesta correcta:** No representa directamente categorías de individuos mediante variables y cuantificadores
- Distractor: No permite la negación
- Distractor: No puede formular implicaciones
- Distractor: Requiere necesariamente redes neuronales
- Distractor: Impide distinguir verdadero y falso
- Distractor: Solo funciona sobre magnitudes continuas
- **Explicación:** Para hablar de individuos variables y clases se necesitan mecanismos más expresivos, como la lógica de predicados.

### 24. Si se conocen P y P → Q, ¿qué conclusión permite obtener el modus ponens?

- **Respuesta correcta:** Q
- Distractor: ¬P
- Distractor: ¬Q
- Distractor: P ∧ ¬Q
- Distractor: Q → P
- Distractor: P ↔ ¬Q
- **Explicación:** El modus ponens permite inferir el consecuente cuando se cumple el antecedente de una implicación.

### 25. Si se conocen P → Q y ¬Q, ¿qué conclusión permite obtener el modus tollens?

- **Respuesta correcta:** ¬P
- Distractor: P
- Distractor: Q
- Distractor: P ∧ Q
- Distractor: Q → P
- Distractor: ¬P → Q
- **Explicación:** Si Q no se cumple y P implicaría Q, entonces P no puede cumplirse.

### 26. ¿Qué permite representar una pertenencia difusa en lugar de la pertenencia clásica?

- **Respuesta correcta:** Grados intermedios de pertenencia a un conjunto
- Distractor: Solo valores verdadero o falso
- Distractor: Únicamente sucesos ordenados por tiempo
- Distractor: Exclusivamente relaciones entre dos predicados
- Distractor: Siempre probabilidades condicionadas sobre individuos
- Distractor: Únicamente afirmaciones que nunca podrán revisarse
- **Explicación:** Los conjuntos difusos permiten grados de pertenencia como los de conceptos graduales del lenguaje natural.

### 27. ¿Por qué son relevantes las lógicas no monótonas en sistemas basados en conocimiento?

- **Respuesta correcta:** Permiten revisar conclusiones anteriores cuando aparece nueva información
- Distractor: Garantizan que ninguna conclusión se retire jamás
- Distractor: Sustituyen todos los hechos por grados entre cero y uno
- Distractor: Impiden utilizar reglas con negación
- Distractor: Permiten resolver solamente problemas lineales
- Distractor: Exigen que todos los conocimientos sean atemporales
- **Explicación:** Nuevas evidencias pueden invalidar conclusiones y exigir revisar inferencias dependientes.

### 28. ¿Qué mecanismo facilitan las redes semánticas cuando se define una subcategoría de otra?

- **Respuesta correcta:** La herencia de propiedades de categorías más generales
- Distractor: El cálculo de gradientes neuronales
- Distractor: La conversión automática a código máquina
- Distractor: La eliminación de todas las relaciones entre conceptos
- Distractor: El entrenamiento exclusivamente supervisado
- Distractor: La asignación aleatoria de predicados
- **Explicación:** Las redes semánticas organizan conceptos y relaciones, permitiendo heredar propiedades sin repetirlas.

## Capítulo 5

### 29. ¿Qué elementos intervienen en el modelo básico de neurona artificial de los apuntes?

- **Respuesta correcta:** Entradas ponderadas, agregación, función de activación y salida
- Distractor: Una base de hechos, reglas y motor de inferencia
- Distractor: Un grafo de estados, operadores y prueba de meta
- Distractor: Un vector de distancias sin activación
- Distractor: Una cola FIFO y un puntero de retorno
- Distractor: Un árbol de decisión sin parámetros ajustables
- **Explicación:** La neurona combina entradas mediante pesos y aplica una activación para producir su salida.

### 30. En una neurona binaria de McCulloch y Pitts, ¿cuál es la salida si z ≥ 0 usando la función escalón descrita?

- **Respuesta correcta:** 1
- Distractor: 0
- Distractor: -1
- Distractor: z
- Distractor: 1/(1+e^(-z))
- Distractor: No tiene salida definida
- **Explicación:** Los apuntes definen la salida binaria como 1 cuando z es no negativo, y 0 en caso contrario.

### 31. ¿Cuál es la salida de una neurona ReLU cuando su entrada neta es negativa?

- **Respuesta correcta:** 0
- Distractor: El mismo valor negativo
- Distractor: 1
- Distractor: La mitad del valor absoluto
- Distractor: La sigmoide de la entrada
- Distractor: El cuadrado de la entrada
- **Explicación:** La activación rectificada toma máximo(0,z); corta las entradas negativas.

### 32. ¿Qué propiedad hace útil la función sigmoide para la clasificación?

- **Respuesta correcta:** Produce valores continuos acotados entre 0 y 1
- Distractor: Solo puede devolver 0 o 1 exactamente
- Distractor: Es una función escalón no derivable
- Distractor: No depende de su entrada
- Distractor: Tiene siempre salida negativa
- Distractor: Genera exclusivamente números enteros
- **Explicación:** La sigmoide transforma la entrada en una salida suave entre cero y uno, útil como puntuación o estimación de clase.

### 33. ¿Qué forma tiene la frontera de decisión de un clasificador formado por una neurona lineal con dos entradas y activación de umbral?

- **Respuesta correcta:** Una recta
- Distractor: Una circunferencia cualquiera
- Distractor: Una curva cerrada arbitraria
- Distractor: Dos parábolas desconectadas
- Distractor: Una nube de puntos sin frontera
- Distractor: Una espiral
- **Explicación:** La ecuación w1·x1 + w2·x2 + b = 0 define una recta en dos dimensiones.

### 34. ¿Qué significa η en la regla de actualización de pesos del perceptrón?

- **Respuesta correcta:** La tasa o coeficiente de aprendizaje
- Distractor: El número total de ejemplos del conjunto de entrenamiento
- Distractor: El error de clasificación ya acumulado
- Distractor: La salida deseada de la neurona
- Distractor: La función de activación
- Distractor: La cantidad de capas ocultas
- **Explicación:** η controla la magnitud del ajuste de pesos en cada iteración.

### 35. ¿Por qué un perceptrón de una sola capa no puede representar la función XOR?

- **Respuesta correcta:** Porque las clases de XOR no son separables mediante una única frontera lineal
- Distractor: Porque XOR tiene cuatro valores de entrada posibles
- Distractor: Porque el perceptrón solo admite entradas booleanas
- Distractor: Porque XOR necesita una función de coste convexa
- Distractor: Porque la salida de XOR siempre es real
- Distractor: Porque no existe ningún conjunto de entrenamiento para XOR
- **Explicación:** La tabla XOR no puede dividirse mediante una recta en el plano de dos entradas; hace falta composición no lineal multicapa.

## Capítulo 6

### 36. Según la definición de aprendizaje automático utilizada en los apuntes, ¿cuándo aprende un programa?

- **Respuesta correcta:** Cuando mejora su rendimiento P en una tarea T gracias a la experiencia E
- Distractor: Cuando incrementa su memoria RAM independientemente del resultado
- Distractor: Cuando necesita menos líneas de código para compilar
- Distractor: Cuando su interfaz se vuelve más sencilla
- Distractor: Cuando evita medir su desempeño
- Distractor: Cuando realiza una tarea una sola vez sin experiencia
- **Explicación:** La definición articula experiencia E, tarea T y una medida de rendimiento P cuya mejora constituye aprendizaje.

### 37. ¿Cuál es el rasgo distintivo del aprendizaje supervisado?

- **Respuesta correcta:** Disponer de ejemplos de entrenamiento con salidas esperadas asociadas
- Distractor: Utilizar datos sin ningún tipo de etiqueta y buscar grupos
- Distractor: Recibir únicamente recompensas después de actuar
- Distractor: No necesitar una medida de error
- Distractor: Trabajar necesariamente con redes recurrentes
- Distractor: Rechazar cualquier conjunto de entrenamiento
- **Explicación:** En supervisado se aprende una correspondencia entre entradas y salidas etiquetadas.

### 38. ¿Qué señal guía el aprendizaje por refuerzo según los apuntes?

- **Respuesta correcta:** Recompensas o penalizaciones asociadas al comportamiento
- Distractor: Etiquetas correctas de cada dato en todos los pasos
- Distractor: Distancias fijas entre centroides
- Distractor: Un listado completo de reglas lógicas
- Distractor: Errores en una regresión lineal únicamente
- Distractor: Un conjunto de pares entrada-salida sin interacción
- **Explicación:** En aprendizaje por refuerzo se informa sobre lo favorable o desfavorable de determinadas decisiones.

### 39. En el ejemplo de una inmobiliaria, ¿qué tipo de problema es estimar el precio de una vivienda a partir de su superficie?

- **Respuesta correcta:** Regresión
- Distractor: Clasificación binaria
- Distractor: Agrupamiento no supervisado
- Distractor: Encadenamiento hacia atrás
- Distractor: Búsqueda en anchura
- Distractor: Deducción proposicional
- **Explicación:** Predecir un precio numérico continuo es regresión, no asignación de categorías.

### 40. ¿Por qué se elevan al cuadrado las diferencias entre predicción y valor real en el error cuadrático medio?

- **Respuesta correcta:** Para penalizar los errores sin que diferencias de signo opuesto se cancelen
- Distractor: Para forzar que las predicciones sean siempre positivas
- Distractor: Para convertir cada ejemplo en una clase binaria
- Distractor: Para eliminar toda sensibilidad a valores extremos
- Distractor: Para imponer que la función sea sigmoidal
- Distractor: Para sustituir el número de ejemplos por su cuadrado
- **Explicación:** El cuadrado elimina la cancelación por signo y penaliza con más fuerza desviaciones grandes.

### 41. ¿Qué pretende conseguir una actualización mediante descenso de gradiente?

- **Respuesta correcta:** Mover los parámetros en dirección opuesta al gradiente para reducir el coste
- Distractor: Aumentar siempre la función de coste
- Distractor: Fijar todos los parámetros a cero en cada iteración
- Distractor: Seleccionar una muestra sin calcular pérdida
- Distractor: Cambiar las etiquetas originales
- Distractor: Buscar la clase con mayor probabilidad sin ajustar parámetros
- **Explicación:** El gradiente indica la dirección de mayor aumento local; restarlo persigue disminuir el valor de la función de coste.

### 42. ¿Qué riesgo existe si la tasa de aprendizaje del descenso de gradiente es demasiado grande?

- **Respuesta correcta:** Que el proceso oscile o no converja
- Distractor: Que el algoritmo deje de tener variables de entrada
- Distractor: Que la función de coste sea necesariamente lineal
- Distractor: Que todas las salidas se vuelvan discretas
- Distractor: Que el conjunto de entrenamiento pierda ejemplos
- Distractor: Que el modelo pase automáticamente a ser no supervisado
- **Explicación:** Una tasa excesiva puede sobrepasar repetidamente la región del mínimo y provocar inestabilidad.

### 43. ¿Qué función se utiliza en los apuntes para obtener salidas acotadas entre 0 y 1 en regresión logística?

- **Respuesta correcta:** La sigmoide
- Distractor: La función identidad
- Distractor: La función escalón exclusivamente
- Distractor: La distancia Manhattan
- Distractor: El producto escalar sin transformación
- Distractor: La media aritmética de etiquetas
- **Explicación:** La hipótesis de regresión logística emplea la sigmoide para dar una salida interpretable en clasificación binaria.

### 44. ¿Qué caracteriza al sobreaprendizaje de un modelo?

- **Respuesta correcta:** Ajustarse demasiado al entrenamiento y generalizar mal a datos nuevos
- Distractor: Tener necesariamente un error alto sobre entrenamiento y prueba
- Distractor: Usar muy pocas variables y no converger nunca
- Distractor: Entrenar sin función de coste
- Distractor: Resolver un problema sin etiquetas
- Distractor: Minimizar la complejidad del modelo en exceso
- **Explicación:** Overfitting significa capturar peculiaridades del entrenamiento que no representan bien casos no vistos.

## Capítulo 7

### 45. ¿Qué capacidad aportan las redes multicapa frente a un clasificador monocapa con frontera lineal?

- **Respuesta correcta:** Representar fronteras de decisión no lineales mediante composición de neuronas
- Distractor: Eliminar por completo la necesidad de datos de entrenamiento
- Distractor: Garantizar que el entrenamiento siempre encuentra el óptimo global
- Distractor: Prescindir de funciones de activación
- Distractor: Evitar todos los errores de generalización
- Distractor: Interpretar siempre cada peso de forma intuitiva
- **Explicación:** Varias capas con activaciones apropiadas permiten construir funciones de clasificación no lineales.

### 46. ¿Para qué se utiliza la retropropagación del error durante el entrenamiento de una red multicapa?

- **Respuesta correcta:** Calcular cómo contribuyen los pesos de las distintas capas al error para actualizarlos
- Distractor: Elegir automáticamente la cantidad de datos de entrenamiento
- Distractor: Sustituir todos los pesos por reglas simbólicas
- Distractor: Ejecutar inferencia sin entradas
- Distractor: Medir solamente la precisión final sin cambiar parámetros
- Distractor: Evitar evaluar derivadas de funciones de activación
- **Explicación:** Backpropagation propaga señales de error desde la salida hacia capas anteriores para calcular actualizaciones de los pesos.

### 47. ¿Por qué el error de una neurona oculta depende de varias neuronas de la capa siguiente?

- **Respuesta correcta:** Porque su salida puede contribuir a los errores de todas las neuronas que reciben sus conexiones
- Distractor: Porque las neuronas ocultas no tienen pesos
- Distractor: Porque todas las neuronas de salida siempre generan la misma respuesta
- Distractor: Porque el error no depende de las conexiones
- Distractor: Porque el gradiente se calcula solo en la entrada
- Distractor: Porque las salidas de la red son independientes de sus capas ocultas
- **Explicación:** Cada conexión hacia la capa siguiente transmite parte de la influencia de esa neurona oculta en el error global.

### 48. ¿Por qué se requieren derivadas en el método de retropropagación descrito?

- **Respuesta correcta:** Para aplicar la regla de la cadena al calcular cómo cambia el error con los pesos
- Distractor: Para garantizar que cualquier función es lineal
- Distractor: Para eliminar los conjuntos de entrenamiento
- Distractor: Para computar distancias Manhattan entre clases
- Distractor: Para ordenar ejemplos por fecha
- Distractor: Para evitar el cálculo de funciones de coste
- **Explicación:** La retropropagación aplica la regla de la cadena a composiciones de funciones para calcular gradientes.

### 49. ¿Qué dificultad interpretativa destacan los apuntes sobre las redes profundas?

- **Respuesta correcta:** Sus decisiones pueden depender de patrones repartidos entre muchos parámetros difíciles de interpretar
- Distractor: Solo pueden aprender criterios escritos como reglas lógicas
- Distractor: No admiten ningún parámetro entrenable
- Distractor: Sus salidas carecen de toda relación con las entradas
- Distractor: Es imposible calcular el error de salida
- Distractor: Toda neurona representa explícitamente un concepto humano
- **Explicación:** La información aprendida está distribuida en pesos y activaciones, por lo que atribuir una decisión a una causa simple resulta difícil.

## Capítulo 8

### 50. ¿Cuál de estos riesgos se menciona explícitamente al hablar de las repercusiones de la IA?

- **Respuesta correcta:** Impactos sobre la privacidad y la seguridad física o psicológica
- Distractor: La desaparición necesaria de todo trabajo humano
- Distractor: La imposibilidad matemática de usar redes neuronales
- Distractor: La eliminación completa del error humano
- Distractor: La necesidad de usar siempre hardware especializado
- Distractor: La desaparición automática de los sesgos sociales
- **Explicación:** El capítulo de ética menciona efectos sobre privacidad, seguridad física y seguridad psicológica.

### 51. ¿Qué dilema ético presentan los apuntes mediante el ejemplo de vehículos autónomos?

- **Respuesta correcta:** Cómo decidir entre alternativas que pueden causar daño, como proteger ocupantes o minimizar víctimas
- Distractor: Cómo elegir el algoritmo más rápido para ordenar carreteras
- Distractor: Cómo reducir el consumo eléctrico de un centro de datos
- Distractor: Cómo entrenar un perceptrón con XOR
- Distractor: Cómo calcular la distancia Manhattan de un trayecto
- Distractor: Cómo representar un mapa mediante lógica proposicional
- **Explicación:** El ejemplo plantea conflictos entre posibles criterios de seguridad cuando ninguna opción evita necesariamente todo daño.

