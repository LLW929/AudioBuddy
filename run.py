"""启动入口（源码运行：python run.py）。"""

import sys

from audiobuddy.app import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))