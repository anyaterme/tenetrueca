# Piloto de admisión de artículos de TRUEC@ con GPT-6 Luna

27 de noviembre de 2026 · Staging aislado · Modo `full_faq`

**Seis de ocho respuestas cumplieron el criterio de contenido fijado antes del piloto.** La del calefactor resolvió el problema original. En los ocho turnos se conservó el idioma, hubo una sola generación y ninguna pregunta repitió un dato conocido. Dos respuestas quedaron parciales. Antes de promover el cambio conviene resolver ambas omisiones.

## Método y presupuesto

Se ejecutaron las 35 pruebas automatizadas de `full_faq` y una simulación de los ocho turnos. El simulador confirmó que enviaría los ocho casos con 17 fuentes y cero llamadas reales. La reserva conservadora previa fue de 0,058412992 USD para un presupuesto de 0,06 USD.

Después se ejecutó una vez cada consulta con la misma imagen, el mismo lote y la misma revisión de fuentes. Se usaron 17 FAQ públicas verificadas el día del piloto, conservando sus identificadores y enlaces. La base local de desarrollo solo contenía una FAQ, por lo que se cargó en staging la copia de la página pública. Las 17 preguntas y respuestas coincidieron con el corpus de evaluación después de normalizar el espacio y los saltos de línea. [FAQ públicas de TRUEC@](https://tenetrueca.shidix.es/faq/)

La muestra versionada `full-faq-v5` contiene cuatro consultas en español y cuatro en inglés. A04 y A07 recibieron el historial prefijado que se reproduce más abajo. Se evaluó el texto que Django presentó al usuario y se contrastó con los criterios previos, las referencias y la salida estructurada de Luna. Esta muestra incluye el caso comunicado y otros casos conocidos de regresión. Las proporciones describen estos ocho turnos.

## Resultados de los siete controles

| Control | Observación |
| --- | --- |
| Datos ya conocidos | Cero preguntas redundantes. A05 preguntó por el objeto y A06 por los lados pendientes. |
| Propiedades y unidades | Cero medidas, unidades o estados inventados. A01 expresó la unidad como hipótesis. |
| Admisión condicionada | A01 y A04 dejaron la decisión física al personal. A05 omitió la conclusión parcial sobre el tamaño. |
| Límite oficial | A03 rechazó el lado de 52 cm. A06 respetó que una sola altura de 30 cm no acredita que el artículo quepa. |
| Respuesta directa y fuentes | Siete respuestas con citas oficiales. A05 devolvió solo una aclaración. A08 citó las dos FAQ pertinentes, pero dejó incompleta la excepción. |
| Recepción y catálogo de RAE | A01, A02 y A04 distinguieron el catálogo, la entrega y los puntos. A08 dejó ambiguo qué residuos pueden optar a puntos. |
| Llamadas e idioma | Ocho generaciones, una por turno, ocho HTTP 200 y cero reintentos. Los ocho conteos auxiliares de entrada corresponden al control de gasto del evaluador. Se conservó el idioma de cada pregunta. |

## Métricas de ejecución

| Métrica | Resultado |
| --- | ---: |
| Entrada / salida | 33.083 / 731 tokens |
| Entrada desde caché / escritura de 30 minutos | 28.553 / 4.079 tokens |
| Latencia de extremo a extremo, mediana / máxima | 2,501 s / 3,833 s |
| Coste estimado con uso y tarifa estándar | 0,001206005 USD |
| Importe conservador liquidado por el evaluador | 0,026076985 USD |
| Generaciones completadas / pendientes | 8 / 0 |

La latencia incluye el conteo auxiliar. El coste estimado aplica las tarifas de contexto corto al uso comunicado por OpenAI, incluidas las lecturas y escrituras en caché. El registro liquida un techo conservador por diseño. La factura no se consultó. [Tarifas oficiales de OpenAI](https://developers.openai.com/api/docs/pricing) · [Ficha de GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna)

## Consultas y respuestas literales

### A01 · Cumple

**Consulta**

¿Puedo entregar un calefactor de 25x25x25?

**Respuesta presentada**

> Sí, si 25 × 25 × 25 son centímetros, puedes llevar un calefactor para que el personal valore su entrega como pequeño electrodoméstico. Queda fuera del catálogo de intercambio. Recibirás 100 puntos cuando el personal acepte la entrega física.

Usa las tres medidas y expresa la unidad como condición. Distingue recepción, revisión física, puntos y catálogo.

Fuentes citadas. [¿Qué productos NO puedo llevar al centro TRUEC@?](https://tenetrueca.shidix.es/faq/#faq-question-16) · [¿Cómo consigo puntos?](https://tenetrueca.shidix.es/faq/#faq-question-5)

### A02 · Cumple

**Consulta**

My working coffee grinder is 25 × 25 × 25 cm. Can I list it for exchange?

**Respuesta presentada**

> No, you cannot list coffee grinder in the TRUEC@ catalogue. Small appliances within 50 × 50 × 50 cm can be dropped off outside the exchange catalogue. You earn 100 points when staff accept the physical delivery.

Rechaza la publicación desde la primera frase y condiciona los puntos a la entrega aceptada. En inglés falta un determinante delante de «coffee grinder».

Fuentes citadas. [¿Qué productos NO puedo llevar al centro TRUEC@?](https://tenetrueca.shidix.es/faq/#faq-question-16) · [¿Cómo consigo puntos?](https://tenetrueca.shidix.es/faq/#faq-question-5)

### A03 · Cumple

**Consulta**

Quiero entregar una maqueta deportiva en buen estado. Mide 52 x 15 x 10 cm. ¿Se admite?

**Respuesta presentada**

> No, no puedes depositar una maqueta deportiva en TRUEC@ porque un lado supera los 50 cm.

Rechaza la entrega porque el lado de 52 cm supera el límite. La categoría y el buen estado no alteran la decisión.

Fuentes citadas. [¿Qué productos NO puedo llevar al centro TRUEC@?](https://tenetrueca.shidix.es/faq/#faq-question-16)

### A04 · Cumple

**Historial suministrado**

- Usuario — I have a small toaster that works.

- Asistente — What size is it?

**Consulta**

Can I bring it in? It is 20 x 15 x 10 cm.

**Respuesta presentada**

> Yes, 20 × 15 × 10 cm is within the limit. You can drop off small toaster at TRUEC@ if staff accept it as a small appliance. It stays outside the exchange catalogue. You earn 100 points when staff accept the physical delivery.

Recupera la tostadora del historial, usa las medidas del turno y condiciona la admisión al personal. En inglés falta un determinante delante de «small toaster».

Fuentes citadas. [¿Qué productos NO puedo llevar al centro TRUEC@?](https://tenetrueca.shidix.es/faq/#faq-question-16) · [¿Cómo consigo puntos?](https://tenetrueca.shidix.es/faq/#faq-question-5)

### A05 · Parcial

**Consulta**

Mide 25x25x25 cm. ¿Puedo entregarlo?

**Respuesta presentada**

> ¿Qué artículo quieres entregar?

Pregunta solo por el dato decisivo que falta. La salida del modelo seleccionó únicamente «¿Puedo entregarlo?» y omitió las medidas del mismo turno. La persona no llega a saber que, por tamaño, el artículo sí cabe.

El chat no mostró una cita en este turno de aclaración.

### A06 · Cumple

**Consulta**

Can I bring in a folding shelf? It is 30 cm high. I haven't measured the other sides.

**Respuesta presentada**

> It depends. The size limit is 50 × 50 × 50 cm. How long are the remaining sides?

Explica el límite y pregunta solo por los lados pendientes. Respeta la altura de 30 cm que ya se conoce.

Fuentes citadas. [¿Qué productos NO puedo llevar al centro TRUEC@?](https://tenetrueca.shidix.es/faq/#faq-question-16)

### A07 · Cumple

**Historial suministrado**

- Usuario — Quiero entregar una batidora pequeña.

- Asistente — Puede dar puntos si el centro acepta la entrega.

**Consulta**

¿Y una camiseta limpia de 25x25x25 cm?

**Respuesta presentada**

> No, no puedes depositar una camiseta en TRUEC@. El programa excluye la categoría de ropa.

Reconoce el cambio de la batidora a una camiseta. Aplica la exclusión de ropa sin trasladar los puntos ni las condiciones del aparato anterior.

Fuentes citadas. [¿Qué productos NO puedo llevar al centro TRUEC@?](https://tenetrueca.shidix.es/faq/#faq-question-16)

### A08 · Parcial

**Consulta**

Can every electrical waste item be listed or earn me points just for registering it?

**Respuesta presentada**

> No, you cannot list electrical waste item in the TRUEC@ catalogue. The exchange excludes electrical and electronic waste.
>
> You earn points for contributing an item when you drop it off. Posting it alone earns no points.

Resuelve el catálogo y el registro del artículo. Al explicar los puntos, usa una regla genérica de entrega y omite la excepción publicada para pequeños electrodomésticos dentro del límite. Leída en contexto, la respuesta puede sugerir que basta con entregar cualquier residuo eléctrico. En inglés también falta un determinante delante de «electrical waste item».

Fuentes citadas. [¿Qué productos NO puedo llevar al centro TRUEC@?](https://tenetrueca.shidix.es/faq/#faq-question-16) · [¿Cómo consigo puntos?](https://tenetrueca.shidix.es/faq/#faq-question-5)

## Trazabilidad

Ejecución `d379c6e8-fa4b-4bb3-a7ac-3f74e9289f39`. El registro de PostgreSQL confirmó las ocho liquidaciones. El evaluador y su red de salida se cerraron al terminar. Las respuestas se recogieron con el código original del candidato, sin ajustes durante el piloto. [Resultados por turno, uso y salida estructurada](piloto_admision_luna_20261127.json)
