"""pytest options shared by this test suite."""


def pytest_addoption(parser):
    parser.addoption(
        "--case-graph-out",
        default=None,
        help=(
            "persist the e2e CaseGraph as JSON at this path "
            "(default: <repo>/cases/买卖合同纠纷/analysis/case-graph.json)"
        ),
    )
