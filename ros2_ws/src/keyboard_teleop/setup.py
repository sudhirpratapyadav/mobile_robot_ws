from setuptools import setup

package_name = 'keyboard_teleop'

setup(
    name=package_name,
    version='0.1.0',
    packages=[package_name],
    install_requires=['setuptools'],
    zip_safe=True,
    entry_points={
        'console_scripts': [
            'keyboard_teleop = keyboard_teleop.keyboard_teleop_node:main',
            'web_teleop = keyboard_teleop.web_teleop_node:main',
        ],
    },
)
