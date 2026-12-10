"""PyPSA networks through the Basic Model Interface (BMI 2.0), as a rolling-window dispatch component.

Not affiliated with or endorsed by the PyPSA developers.
"""

from .bmi import PypsaBmi
from .config import Config
from .network import check_network

__all__ = ["PypsaBmi", "Config", "check_network"]
__version__ = "0.2.0"
