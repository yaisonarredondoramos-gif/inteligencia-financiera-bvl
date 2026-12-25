from .bcrp import BCRP
from .bvl import BVL
from .smv import SMV
from .sunat import SUNAT

# El orden importa: primero lo rápido y general, al final lo más lento.
CONECTORES = {"bcrp": BCRP, "sunat": SUNAT, "bvl": BVL, "smv": SMV}
