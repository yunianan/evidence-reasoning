"""旧审核导入路径，兼容现有调用方。审核实现由 L4 管理。"""

import sys

from layers.layer4.review import output_review

sys.modules[__name__] = output_review
