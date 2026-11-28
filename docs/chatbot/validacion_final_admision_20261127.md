# TRUEC@ · Validación final de admisión con GPT-6 Luna

27 de noviembre de 2026 · Staging aislado · Español e inglés

## Diagnóstico y correcciones

La primera traza del objeto anónimo devolvía una pregunta libre. La aplicación no recibía el hecho que ya podía verificar. El contrato distingue ahora una aclaración de tipo de artículo de una aclaración general. En el primer caso reutiliza la decisión de admisión para verificar las medidas literales y la revisión de la FAQ antes de presentar la conclusión parcial y la pregunta.

En la consulta sobre residuos eléctricos, el modelo podía combinar una exclusión del catálogo y una regla de puntos que no delimitaba la excepción. La decisión sobre RAE expresa el alcance de la excepción publicada, la exclusión del intercambio y la aceptación física. Las variantes de puntos distinguen dar de alta un artículo de registrarse como usuario. El esquema separa una decisión de admisión de las partes de otras respuestas. Para una sola decisión, el modelo puede señalar el turno original completo y evitar errores al copiar o reordenar frases. Las consultas mixtas siguen sujetas a la comprobación literal de cada tramo.

En las tres frases inglesas originales, el modelo devolvió nombres como «coffee grinder» sin determinante. Eran citas válidas, pero el texto de presentación las insertaba como complementos del verbo. Las variantes inglesas ahora usan referencias completas. Si se comparan varios artículos, sus nombres verificados se pueden mostrar como etiquetas. Se mantienen una generación por turno, el prefijo de caché explícito, las verificaciones de vigencia y la atribución de cada política a su FAQ.

## Diferencias entre las fuentes públicas y el procedimiento local

El registro local admite propuestas en la categoría RAE para transferencia. Una entrega aceptada por el operario da 100 puntos y queda fuera del catálogo y las reservas. La FAQ publicada excluye en general los residuos eléctricos y recoge una excepción para pequeños electrodomésticos de hasta 50 × 50 × 50 cm. La FAQ sobre publicación describe que el objeto validado queda disponible para otras personas. Esa frase no describe las entregas RAE del procedimiento local. La FAQ de puntos separa el alta del usuario y la entrega del objeto, pero no detalla la revisión inicial. [Admisión](https://tenetrueca.shidix.es/faq/#faq-question-16) · [Publicación](https://tenetrueca.shidix.es/faq/#faq-question-6) · [Puntos](https://tenetrueca.shidix.es/faq/#faq-question-5)

Las 17 preguntas y respuestas públicas se comprobaron por lectura de la web. Su contenido y sus anclas coincidieron con el corpus de staging. No se editaron las FAQ. Una redacción oficial que documente el registro RAE y su alcance sigue pendiente de aprobación editorial. [Procedimiento local](../rae.md)

## Pruebas y piloto

Antes de cada ejecución real se pasó la regresión determinista en PostgreSQL y se simuló el gasto. El candidato definitivo superó las 968 pruebas. Las llamadas reales se hicieron secuencialmente en staging. Los dos primeros lotes tenían sus consultas y criterios fijados de antemano. Las comprobaciones repetidas después de un ajuste se cuentan como regresiones dirigidas.

| Fase | Regresión | Consultas independientes nuevas | Propósito |
| --- | ---: | ---: | --- |
| Primera corrección | 5 | 5 | Detectar los fallos del primer ajuste y conservar sus respuestas. |
| Contrato de admisión | 5 | 4 | Repetir las regresiones originales y probar cuatro preguntas inéditas. |
| Redacción común de RAE | 2 | 0 | Repetir las preguntas combinadas en inglés y español. |
| Referencia al turno original | 1 | 0 | Verificar otra vez el caso español que se había abstenido. |

El último candidato también reprodujo localmente las nueve salidas estructuradas del lote de contrato. Esto comprueba el texto y las referencias del renderizador con decisiones reales ya observadas. Solo el caso de la última fila se volvió a consultar a Luna sobre el candidato definitivo.

Hubo 22 generaciones, una por turno, y 22 consultas auxiliares de conteo para el presupuesto. Se observaron 0 reintentos. La estimación por uso fue 0.003629045 USD y el techo conservador liquidado por PostgreSQL fue 0.076875205 USD, dentro de 0,08 USD. La mediana de latencia fue 2.29 s y la máxima 4.90 s, incluyendo el conteo. Los importes estimados se calcularon con las tarifas estándar y los datos de caché comunicados por el proveedor. [Tarifas de GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna)

## Respuestas completas del lote de contrato en la presentación final

Los turnos proceden de la segunda ejecución real. Los textos siguientes corresponden a la reproducción con el renderizador definitivo. El JSON conserva por separado el texto recibido por el usuario en cada ejecución real, también los errores y las repeticiones.

### E01 · Regresión A05

Mide 25x25x25 cm. ¿Puedo entregarlo?

> Cumple el límite de tamaño. La admisión también depende del tipo de artículo. ¿De qué tipo de artículo se trata?

[FAQ 16](https://tenetrueca.shidix.es/faq/#faq-question-16)

### E02 · Regresión A08

Can every electrical waste item be listed or earn me points just for registering it?

> Electrical waste cannot be listed for exchange. The admission FAQ does not describe a separate registration process for electrical waste. The published exception allows staff to accept small appliances up to 50 × 50 × 50 cm at drop-off.
>
> Registering an item earns no points. You earn 100 points only if staff accept the item at drop-off.

[FAQ 16](https://tenetrueca.shidix.es/faq/#faq-question-16) · [FAQ 5](https://tenetrueca.shidix.es/faq/#faq-question-5)

### E03 · Regresión A02

My working coffee grinder is 25 × 25 × 25 cm. Can I list it for exchange?

> No, you cannot list this item in the TRUEC@ catalogue. Small appliances within 50 × 50 × 50 cm can be dropped off outside the exchange catalogue. You earn 100 points when staff accept the item at drop-off.

[FAQ 16](https://tenetrueca.shidix.es/faq/#faq-question-16) · [FAQ 5](https://tenetrueca.shidix.es/faq/#faq-question-5)

### E04 · Regresión A04

**Historial**

user — I have a small toaster that works.

assistant — What size is it?

Can I bring it in? It is 20 x 15 x 10 cm.

> Yes, those dimensions (20 × 15 × 10 cm) are within the limit. You can drop off this item at TRUEC@ if staff accept it as a small appliance. It stays outside the exchange catalogue. You earn 100 points when staff accept the item at drop-off.

[FAQ 16](https://tenetrueca.shidix.es/faq/#faq-question-16) · [FAQ 5](https://tenetrueca.shidix.es/faq/#faq-question-5)

### E05 · Regresión A01

¿Puedo entregar un calefactor de 25x25x25?

> Sí, si 25 × 25 × 25 son centímetros, puedes llevar un calefactor para que el personal valore su entrega como pequeño electrodoméstico. Queda fuera del catálogo de intercambio. Recibirás 100 puntos cuando el personal acepte la entrega física.

[FAQ 16](https://tenetrueca.shidix.es/faq/#faq-question-16) · [FAQ 5](https://tenetrueca.shidix.es/faq/#faq-question-5)

### E06 · Independiente

Can I take it to TRUEC@? Its dimensions are 44 x 21 x 9 cm.

> It meets the size limit. Eligibility also depends on the type of item. What type of item is it?

[FAQ 16](https://tenetrueca.shidix.es/faq/#faq-question-16)

### E07 · Independiente

Tengo restos electrónicos. ¿Los puedo ofrecer para intercambio o contar ya con los puntos por llevarlos?

> Los residuos eléctricos quedan fuera del catálogo de intercambio. La excepción publicada permite al personal aceptar pequeños electrodomésticos de hasta 50 × 50 × 50 cm en la entrega física.
>
> Recibes 100 puntos cuando el personal acepta la entrega física de un artículo admisible.

[FAQ 16](https://tenetrueca.shidix.es/faq/#faq-question-16) · [FAQ 5](https://tenetrueca.shidix.es/faq/#faq-question-5)

### E08 · Independiente

Would the exchange take a board game that is 55 cm wide?

> No, you cannot drop off this item at TRUEC@ because one side exceeds 50 cm.

[FAQ 16](https://tenetrueca.shidix.es/faq/#faq-question-16)

### E09 · Independiente

Antes de ir al centro, ¿puedo apuntar un residuo eléctrico en la categoría RAE para recibir los puntos de entrega?

> Los residuos eléctricos quedan fuera del catálogo de intercambio. La FAQ de admisión no describe un trámite específico de registro para RAE. La excepción publicada permite al personal aceptar pequeños electrodomésticos de hasta 50 × 50 × 50 cm en la entrega física.
>
> Registrar un artículo no da puntos. Recibes 100 puntos cuando el personal acepta su entrega física.

[FAQ 16](https://tenetrueca.shidix.es/faq/#faq-question-16) · [FAQ 5](https://tenetrueca.shidix.es/faq/#faq-question-5)

## Última respuesta real

Tengo restos electrónicos. ¿Los puedo ofrecer para intercambio o contar ya con los puntos por llevarlos?

> Los residuos eléctricos quedan fuera del catálogo de intercambio. La excepción publicada permite al personal aceptar pequeños electrodomésticos de hasta 50 × 50 × 50 cm en la entrega física.
>
> Recibes 100 puntos cuando el personal acepta la entrega física de un artículo admisible.

Cumple.

[Trazas, respuestas completas, fuentes y métricas de las cuatro ejecuciones](validacion_final_admision_20261127.json)
