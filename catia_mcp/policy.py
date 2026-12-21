"""Operations exposed by the built-in read-only server mode."""

# Tools exposed in read-only mode: they inspect and measure, and never create,
# modify, save or export anything. catia_open_document is included because
# reading a model requires opening it; closing and saving are not.
READ_ONLY_TOOLS = frozenset(
    {
        "catia_connect",
        "catia_disconnect",
        "catia_diagnose",
        "catia_open_document",
        "catia_list_documents",
        "catia_get_active_document_info",
        "catia_get_parameters",
        "catia_get_inertia",
        "catia_get_bounding_box",
        "catia_measure_distance",
        "catia_list_features",
        "catia_list_bodies",
        "catia_list_faces",
        "catia_list_edges",
        "catia_list_relations",
        "catia_list_components",
        "catia_list_constraints",
        "catia_gsd_list_elements",
        "catia_sketch_get_geometry",
        "catia_drawing_list_view_geometry",
        "catia_kin_get_mechanism_info",
    }
)
