from setuptools import setup

package_name = 't265_reader'

setup(
    name=package_name,
    version='0.1.0',
    packages=[package_name],
    install_requires=['setuptools'],
    zip_safe=True,
    entry_points={
        'console_scripts': [
            't265_reader_node = t265_reader.t265_reader_node:main',
        ],
    },
)
