import argparse

from .product_home import ProductSurface
from .ui import launch


def main() -> None:
    parser = argparse.ArgumentParser(description="本地 AI 工作台")
    parser.add_argument(
        "--product",
        choices=tuple(item.value for item in ProductSurface),
        default="",
        help="直接进入指定产品；不传时显示折叠式产品首页",
    )
    arguments = parser.parse_args()
    launch(arguments.product or None)


if __name__ == "__main__":
    main()
