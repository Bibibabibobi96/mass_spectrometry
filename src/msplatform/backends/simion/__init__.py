"""SIMION domain operations; pure compilation starts no native process."""

from .compiler import CompiledSimionGeometry as CompiledSimionGeometry
from .operations import build_geometry as build_geometry
from .operations import compile_geometry as compile_geometry
from .operations import prepare_model as prepare_model
from .operations import solve_fields as solve_fields
from .operations import trace_particles as trace_particles
from .trajectory_analysis import analyze as analyze

from .split_scalar_workbench import prepare_split_scalar_world as prepare_split_scalar_world
