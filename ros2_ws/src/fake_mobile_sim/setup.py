import os
from glob import glob
from setuptools import setup, find_packages

package_name = "fake_mobile_sim"

setup(
    name=package_name,
    version="0.2.0",
    packages=find_packages(include=[package_name, f"{package_name}.*"]),
    data_files=[
        ("share/ament_index/resource_index/packages",
            ["resource/" + package_name]),
        (os.path.join("share", package_name), ["package.xml"]),
        (os.path.join("share", package_name, "launch"), glob("launch/*.py")),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="jetson",
    maintainer_email="jetson@example.com",
    description="3D raycaster fake robot — ROS node + v4l2loopback fake camera.",
    license="MIT",
    entry_points={
        "console_scripts": [
            "fake_robot = fake_mobile_sim.fake_robot:main",
        ],
    },
)
