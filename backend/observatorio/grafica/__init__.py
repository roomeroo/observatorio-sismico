"""Gráfica configurable del panel.

Flujo: petición en lenguaje natural (solo administrador) → el modelo local devuelve
una especificación JSON → se valida aquí contra listas cerradas → consultas fijas y
parametrizadas → seaborn dibuja un PNG. El modelo nunca escribe SQL, código ni texto
que acabe en el panel: el título se construye a partir de la especificación validada.
"""
