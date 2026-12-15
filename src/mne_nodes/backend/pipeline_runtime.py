"""Bookkeeping used by readable exported pipeline scripts."""

from copy import deepcopy


class PipelineRuntime:
    """Track node inputs, outputs and provenance for one pipeline item."""

    def __init__(self, controller, provenance, source, item, target, plan, cache):
        self.controller = controller
        self.provenance = provenance
        self.source = source
        self.item = item
        self.target = target
        self.plan = plan
        self.cache = cache
        self.data = {}

    @staticmethod
    def call(name, function):
        """Run a node with framed progress output."""
        from mne_nodes.backend import process_log

        with process_log.function(name):
            return function()

    def cached(self, name, key, call, *, rich_output=False):
        """Run or reuse a subject-level call, preserving its mutable inputs."""
        if key in self.cache:
            if rich_output:
                from mne_nodes.backend import process_log

                process_log.function_cached(name)
            return deepcopy(self.cache[key])
        if rich_output:
            from mne_nodes.backend import process_log

            with process_log.function(name):
                result = call()
        else:
            result = call()
        self.cache[key] = deepcopy(result)
        return result

    def inputs(self, node, loaded):
        """Bind newly loaded inputs and return the node's isolated inputs."""
        info = self.plan[node]
        for parameter, value in loaded.items():
            key, dataset = info["sources"][parameter]
            self.data[key] = value
            name = ":".join(key)
            if dataset:
                sources = (
                    () if key[1] in {"subject", "anat"} else self.provenance.sources
                )
                self.provenance.add(name, sources)
            else:
                self.provenance.alias(name, info["loaded_names"][parameter])
        values = {
            parameter: self.data[key] for parameter, (key, _) in info["sources"].items()
        }
        if info["clone"]:
            values = deepcopy(values)
        for key in info["release"]:
            del self.data[key]
        return values

    def outputs(self, node, values, parameters):
        """Record a node's outputs and retain those needed downstream."""
        info = self.plan[node]
        self.provenance.compute(
            list(values),
            node,
            parameters,
            info["provenance_inputs"],
            context=self.controller.processing_context(
                node, info["context"], self.source
            ),
        )
        for output in info["retained"]:
            key = (node, output)
            self.data[key] = values[output]
            self.provenance.alias(":".join(key), output)

    def save(self, node, output, data, writer):
        """Save node output, including condition files and provenance."""
        info = self.plan[node]["save"][output]
        fields = info["fields"]
        if not self.source:
            raise ValueError(f"No recording is known to save '{output}' for {node}.")
        base = self.source if self.target == "file" else self.source[0]

        def path_for(condition=None):
            updates = {**fields, "root": self.controller.deriv_root, "check": False}
            if self.target == "group":
                updates["subject"] = self.item
            if condition is not None:
                updates["description"] = self.controller.condition_label(condition)
            path = base.copy().update(**updates)
            return path.fpath if self.target == "file" else path

        def save_one(value, condition=None):
            path = path_for(condition)
            if self.target == "file":
                path.parent.mkdir(parents=True, exist_ok=True)
            else:
                path.mkdir(exist_ok=True)
            kwargs = (
                self.controller.get_output_meta(node, output).get("write_kwargs") or {}
            )
            if info["overwrite"]:
                kwargs = {"overwrite": True, **kwargs}

            def write():
                if info["method"]:
                    getattr(value, info["method"])(path, **kwargs)
                else:
                    writer(path, value, **kwargs)

            self.provenance.save(
                output,
                path,
                value,
                info["writer_name"],
                kwargs,
                write,
                node,
                lambda: self.controller.func_parameters(node),
                force=info["force"],
                condition=condition,
                rich_output=info["rich_output"],
            )
            return path

        if info["per_condition"]:
            paths = {
                condition: save_one(value, condition)
                for condition, value in data.items()
            }
            self.provenance.write_condition_manifest(path_for(), paths)
        else:
            save_one(data)
