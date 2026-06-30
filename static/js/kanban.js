/* ============================================================
   Kanban drag & drop — vanilla JS, HTML5 Drag and Drop API.
   Persists moves to the server via the task_move endpoint.
   ============================================================ */
(function () {
    "use strict";

    var board = document.querySelector(".board");
    if (!board) return;
    var moveUrl = board.dataset.moveUrl;
    var dragged = null;

    function getCookie(name) {
        var match = document.cookie.match("(^|;)\\s*" + name + "\\s*=\\s*([^;]+)");
        return match ? decodeURIComponent(match.pop()) : "";
    }

    // --- Drag source: task cards --------------------------------------------
    board.querySelectorAll(".task-card[draggable='true']").forEach(function (card) {
        card.addEventListener("dragstart", function (e) {
            dragged = card;
            card.classList.add("dragging");
            e.dataTransfer.effectAllowed = "move";
            // Some browsers require data to be set for the drag to start.
            e.dataTransfer.setData("text/plain", card.dataset.taskId);
        });
        card.addEventListener("dragend", function () {
            card.classList.remove("dragging");
            dragged = null;
        });
    });

    // --- Drop targets: column task lists ------------------------------------
    board.querySelectorAll(".col-tasks").forEach(function (list) {
        list.addEventListener("dragover", function (e) {
            e.preventDefault();
            e.dataTransfer.dropEffect = "move";
            list.classList.add("drag-over");
            var after = elementAfter(list, e.clientY);
            if (!dragged) return;
            if (after == null) {
                list.appendChild(dragged);
            } else {
                list.insertBefore(dragged, after);
            }
        });

        list.addEventListener("dragleave", function (e) {
            // Only clear when truly leaving the list, not entering a child.
            if (!list.contains(e.relatedTarget)) list.classList.remove("drag-over");
        });

        list.addEventListener("drop", function (e) {
            e.preventDefault();
            list.classList.remove("drag-over");
            if (!dragged) return;
            removeEmptyPlaceholder(list);
            persist(dragged, list);
            refreshCounts();
        });
    });

    // Work out which card the dragged item should be inserted before.
    function elementAfter(list, y) {
        var cards = Array.prototype.slice.call(
            list.querySelectorAll(".task-card:not(.dragging)")
        );
        var closest = { offset: Number.NEGATIVE_INFINITY, element: null };
        cards.forEach(function (card) {
            var box = card.getBoundingClientRect();
            var offset = y - box.top - box.height / 2;
            if (offset < 0 && offset > closest.offset) {
                closest = { offset: offset, element: card };
            }
        });
        return closest.element;
    }

    function removeEmptyPlaceholder(list) {
        var placeholder = list.querySelector(".col-empty");
        if (placeholder) placeholder.remove();
    }

    function persist(card, list) {
        var columnId = list.dataset.columnId;
        var order = Array.prototype.map.call(
            list.querySelectorAll(".task-card"),
            function (c) { return c.dataset.taskId; }
        );
        fetch(moveUrl, {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-CSRFToken": getCookie("csrftoken"),
            },
            body: JSON.stringify({
                task: card.dataset.taskId,
                column: columnId,
                order: order,
            }),
        })
            .then(function (r) { return r.json(); })
            .then(function (data) {
                if (!data.ok) {
                    alert(data.error || "Přesun se nezdařil.");
                    window.location.reload();
                }
            })
            .catch(function () {
                alert("Chyba spojení se serverem.");
                window.location.reload();
            });
    }

    // Keep the per-column counters in sync after a move.
    function refreshCounts() {
        board.querySelectorAll(".board-col").forEach(function (col) {
            var list = col.querySelector(".col-tasks");
            var count = col.querySelector(".col-count");
            if (list && count) {
                count.textContent = list.querySelectorAll(".task-card").length;
            }
        });
    }
})();
