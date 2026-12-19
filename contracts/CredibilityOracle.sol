// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {EIP712} from "@openzeppelin/contracts/utils/cryptography/EIP712.sol";
import {ECDSA} from "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";
import {IProvenanceRegistry} from "./interfaces/IProvenanceRegistry.sol";
import {ICredibilityOracle} from "./interfaces/ICredibilityOracle.sol";

/// @title Registry of ML model versions and their scores
/// @notice The off-chain oracle service submits the result of the model, the model version and the hash
///         of the input data. Everything is stored so that any decision can be audited and reproduced later.
/// @dev A score can be submitted directly by the oracle account (ORACLE_ROLE) or relayed by anyone together
///      with an EIP-712 signature of an account that has ORACLE_ROLE.
contract CredibilityOracle is AccessControl, Pausable, EIP712, ICredibilityOracle {
    /// @notice Role of the oracle service key.
    bytes32 public constant ORACLE_ROLE = keccak256("ORACLE_ROLE");
    /// @notice Role of the ML team that registers model versions.
    bytes32 public constant MODEL_ADMIN_ROLE = keccak256("MODEL_ADMIN_ROLE");
    /// @notice EIP-712 type of a signed score.
    bytes32 public constant SCORE_TYPEHASH = keccak256(
        "ScoreSubmission(uint256 articleId,uint8 fakeProbability,uint32 versionId,bytes32 inputHash,bytes32 explanationDigest,uint256 deadline)"
    );

    /// @notice A registered model version. versionId = index + 1.
    struct ModelVersion {
        bytes32 modelHash;
        bytes32 metadataDigest;
        uint64 registeredAt;
        bool active;
    }

    IProvenanceRegistry public immutable registry;
    /// @notice Current oracle address managed by setOracle.
    address public oracle;

    ModelVersion[] private _versions;
    mapping(uint256 => Score) private _scores;

    event ModelVersionRegistered(uint32 indexed versionId, bytes32 modelHash, string metadataURI);
    event ModelVersionDeactivated(uint32 indexed versionId);
    event ScoreSubmitted(
        uint256 indexed articleId,
        uint8 fakeProbability,
        uint32 indexed versionId,
        address indexed oracle,
        bytes32 inputHash,
        bytes32 explanationDigest,
        string explanationCID
    );
    event OracleReplaced(address indexed previousOracle, address indexed newOracle);

    error ScoreAlreadySubmitted(uint256 articleId);
    error ScoreOutOfRange(uint8 value);
    error InactiveModelVersion(uint32 versionId);
    error ArticleNotFound(uint256 articleId);
    error InputHashMismatch(bytes32 expected, bytes32 actual);
    error ScoreNotFound(uint256 articleId);
    error InvalidModelHash();
    error EmptyCID();
    error SignatureExpired(uint256 deadline);
    error InvalidSigner(address signer);
    error ZeroAddress();

    /// @param admin Receives DEFAULT_ADMIN_ROLE.
    /// @param registry_ ProvenanceRegistry address.
    /// @param oracle_ Initial oracle service account, receives ORACLE_ROLE.
    /// @param modelAdmin Receives MODEL_ADMIN_ROLE.
    constructor(address admin, IProvenanceRegistry registry_, address oracle_, address modelAdmin)
        EIP712("CredibilityOracle", "1")
    {
        if (admin == address(0) || address(registry_) == address(0) || oracle_ == address(0) || modelAdmin == address(0)) {
            revert ZeroAddress();
        }
        registry = registry_;
        oracle = oracle_;
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(ORACLE_ROLE, oracle_);
        _grantRole(MODEL_ADMIN_ROLE, modelAdmin);
    }

    // ------------------------------------------------------------- model versions

    /// @notice Registers a new model version. Existing scores are never recomputed.
    /// @param modelHash SHA-256 or keccak256 of the model artifact.
    /// @param metadataURI IPFS link to the model card and metrics (event only, digest stored).
    /// @return versionId Identifier of the version, starting from 1.
    function registerModelVersion(bytes32 modelHash, string calldata metadataURI)
        external
        onlyRole(MODEL_ADMIN_ROLE)
        returns (uint32 versionId)
    {
        if (modelHash == bytes32(0)) revert InvalidModelHash();
        _versions.push(
            ModelVersion({
                modelHash: modelHash,
                metadataDigest: keccak256(bytes(metadataURI)),
                registeredAt: uint64(block.timestamp),
                active: true
            })
        );
        versionId = uint32(_versions.length);
        emit ModelVersionRegistered(versionId, modelHash, metadataURI);
    }

    /// @notice Deactivates a model version: new scores with it are rejected, old ones stay.
    function deactivateModelVersion(uint32 versionId) external onlyRole(MODEL_ADMIN_ROLE) {
        ModelVersion storage version = _activeVersion(versionId);
        version.active = false;
        emit ModelVersionDeactivated(versionId);
    }

    // ------------------------------------------------------------- scores

    /// @notice Oracle submits the model result for an article.
    /// @param articleId Article identifier in ProvenanceRegistry.
    /// @param fakeProbability Probability that the article is fake, 0..100.
    /// @param versionId Active model version that produced the score.
    /// @param inputHash keccak256 of the text the model actually processed; must equal the registered contentHash.
    /// @param explanationCID IPFS CID of the JSON explanation (top features and contributions).
    function submitScore(
        uint256 articleId,
        uint8 fakeProbability,
        uint32 versionId,
        bytes32 inputHash,
        string calldata explanationCID
    ) external onlyRole(ORACLE_ROLE) whenNotPaused {
        _submit(articleId, fakeProbability, versionId, inputHash, explanationCID, msg.sender);
    }

    /// @notice Same as submitScore, but the transaction can be sent by anyone with the oracle's EIP-712 signature.
    /// @param deadline Last second when the signature is valid.
    /// @param signature ECDSA signature of ScoreSubmission by an account with ORACLE_ROLE.
    function submitScoreSigned(
        uint256 articleId,
        uint8 fakeProbability,
        uint32 versionId,
        bytes32 inputHash,
        string calldata explanationCID,
        uint256 deadline,
        bytes calldata signature
    ) external whenNotPaused {
        if (block.timestamp > deadline) revert SignatureExpired(deadline);
        bytes32 structHash = keccak256(
            abi.encode(
                SCORE_TYPEHASH, articleId, fakeProbability, versionId, inputHash, keccak256(bytes(explanationCID)), deadline
            )
        );
        address signer = ECDSA.recover(_hashTypedDataV4(structHash), signature);
        if (!hasRole(ORACLE_ROLE, signer)) revert InvalidSigner(signer);
        _submit(articleId, fakeProbability, versionId, inputHash, explanationCID, signer);
    }

    // ------------------------------------------------------------- administration

    /// @notice Replaces the oracle key: revokes ORACLE_ROLE from the current oracle and grants it to the new one.
    /// @param newOracle New oracle service account.
    function setOracle(address newOracle) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (newOracle == address(0)) revert ZeroAddress();
        address previous = oracle;
        oracle = newOracle;
        _revokeRole(ORACLE_ROLE, previous);
        _grantRole(ORACLE_ROLE, newOracle);
        emit OracleReplaced(previous, newOracle);
    }

    /// @notice Emergency stop of score submission.
    function pause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _pause();
    }

    /// @notice Lifts the emergency stop.
    function unpause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _unpause();
    }

    // ------------------------------------------------------------- views

    /// @inheritdoc ICredibilityOracle
    function getScore(uint256 articleId) external view returns (Score memory) {
        Score memory score = _scores[articleId];
        if (score.submittedAt == 0) revert ScoreNotFound(articleId);
        return score;
    }

    /// @inheritdoc ICredibilityOracle
    function hasScore(uint256 articleId) external view returns (bool) {
        return _scores[articleId].submittedAt != 0;
    }

    /// @notice Returns a model version by its identifier (starting from 1).
    function getModelVersion(uint32 versionId) external view returns (ModelVersion memory) {
        if (versionId == 0 || versionId > _versions.length) revert InactiveModelVersion(versionId);
        return _versions[versionId - 1];
    }

    /// @notice Number of registered model versions.
    function modelVersionCount() external view returns (uint256) {
        return _versions.length;
    }

    /// @notice EIP-712 domain separator used by the oracle service to sign scores.
    function domainSeparator() external view returns (bytes32) {
        return _domainSeparatorV4();
    }

    // ------------------------------------------------------------- internal

    function _submit(
        uint256 articleId,
        uint8 fakeProbability,
        uint32 versionId,
        bytes32 inputHash,
        string calldata explanationCID,
        address submitter
    ) internal {
        if (!registry.articleExists(articleId)) revert ArticleNotFound(articleId);
        if (_scores[articleId].submittedAt != 0) revert ScoreAlreadySubmitted(articleId);
        if (fakeProbability > 100) revert ScoreOutOfRange(fakeProbability);
        _activeVersion(versionId);
        bytes32 contentHash = registry.getArticle(articleId).contentHash;
        if (inputHash != contentHash) revert InputHashMismatch(contentHash, inputHash);
        if (bytes(explanationCID).length == 0) revert EmptyCID();

        bytes32 explanationDigest = keccak256(bytes(explanationCID));
        _scores[articleId] = Score({
            fakeProbability: fakeProbability,
            versionId: versionId,
            submittedAt: uint64(block.timestamp),
            oracle: submitter,
            inputHash: inputHash,
            explanationDigest: explanationDigest
        });
        emit ScoreSubmitted(articleId, fakeProbability, versionId, submitter, inputHash, explanationDigest, explanationCID);
        registry.setStatus(articleId, IProvenanceRegistry.ArticleStatus.Scored);
    }

    function _activeVersion(uint32 versionId) internal view returns (ModelVersion storage version) {
        if (versionId == 0 || versionId > _versions.length) revert InactiveModelVersion(versionId);
        version = _versions[versionId - 1];
        if (!version.active) revert InactiveModelVersion(versionId);
    }
}
